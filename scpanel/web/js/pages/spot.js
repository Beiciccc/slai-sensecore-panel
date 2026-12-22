/* 抢卡: where the next request should go, and when the ones that wait will start.
 *
 * The plate that leads answers for one job. How long it runs is a word of the sentence and the strip above the clusters; what becomes of
 * such jobs on every cluster are the figures and the rows of cells below. Beside it is my queue around the present moment, and
 * under it when cards were given out and taken back in the last three days, and at what time of the day the queue is short.
 *
 * The question is in the address: #spot?hours=12&size=1&mode=over&cluster=…, mode: what becomes of a job whose card is taken back, cluster: the
 * one that is meant, which stands first and is marked. */

import { advise, chance, computing, ENOUGH, isStorming, lanesOf, LEAST, lengthOf, NEAR, SIZES, SPAN, takes, thanOf, waitOf } from '../core/advice.js';
import { after, local } from '../core/app.js';
import { el, h, classes, memo } from '../core/dom.js';
import { renew, state, use } from '../core/data.js';
import { ago, clamp, clock, isNum, join, now, num, pad2, pct, pctText, spanMin, spanParts, stamp, sum, when } from '../core/format.js';
import { composing, undoes } from '../core/keys.js';
import { bySlot, clusterShort, isDebug, project } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { asked, forecast, isLate, supply, waiting } from '../core/queue.js';
import { go, route, setArgs } from '../core/router.js';
import { saidAbove } from '../core/status.js';
import { openWave, wavesOf, waveTip } from '../core/waves.js';
import { AheadChart, BeatChart, DueChart, heightIn, HoursChart } from '../charts/ahead.js';
import { timeTicks, told, valueTicks, wide } from '../charts/core.js';
import { JobStrip, leadOf, OddsChart, scaleOf, stillOf, WaitChart } from '../charts/odds.js';
import { empty, figure, legend, longName, pending, swatch } from '../parts/bits.js';
import { requestTip, tipFigures, tipHead } from '../parts/cards.js';
import { button, pick, seg } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { icon } from '../parts/icons.js';
import { mood } from '../parts/mood.js';
import { panel } from '../parts/panel.js';
import { copyText } from '../parts/share.js';
import { sockets } from '../parts/sockets.js';

const HOUR = 3600;

export function view() {
  const spot = use('/api/spot', { hours: 72 }, { every: 60 }), ahead = forecast(), list = memo('spot.waiting', [state.snap], waiting), clusters = computing(spot.data || state.snap), ask = asks(clusters);
  const lead = odds(spot, ahead, ask), queue = list.length ? queueing(list, spot, ahead) : null;
  if (ask.cluster) undoes(() => setArgs({ cluster: null }));
  // Where nothing is on record the last days have nothing to say.
  if (spot.data ? !clusters.some(isBusy) : spot.error) return plan('bare', lead, queue);
  const beat = rhythm(spot), day = hours(spot, ahead, ask.size);
  if (list.length > 5) return plan('full', lead, queue, beat, day);
  if (list.length > 2) return plan('few', column('main', lead, beat), column('side', queue, day));
  return clusters.length === 1 ? plan('one', lead, queue, beat, day) : plan('tall', lead, column('side', queue, beat, day));
}

/** How the panels stand: what a short queue leaves free belongs to the cells and to the last days. */
const plan = (name, ...panels) => h('div', { key: 'plan', class: 's-plan is-' + name }, panels);
const column = (key, ...panels) => h('div', { key, class: 's-column' }, panels);
/** Whether cards were given out or taken back there in the last days: a quiet cluster has its hours too. */
const isBusy = (c) => c.hourly.some((r) => r[1] || r[3]);

const at = (minutes) => when(now() + minutes * 60);
/** An average that is more than a day away has no minutes. */
const about = (minutes) => minutes < 1440 ? at(minutes) : when(Math.round((now() + minutes * 60) / HOUR) * HOUR).replace(/0?(\d+):00$/, '$1 点');
const before = (minutes) => join('在', at(minutes)) + ' 前';

/* -------------------------------------------------------------- the question */

/** What becomes of a job whose card is taken back: it starts all over, or goes on from its last checkpoint. */
const MODES = [['over', '从头再跑'], ['on', '能续跑']], KINDS = MODES.map((m) => m[0]);

const held = () => local('spot.held', { n: null });

/** The job in question, {n: its length in columns, size, mode, cluster}. The address says it, so that other pages can ask and an answer can
 *  be passed on. What it does not say is as it was the last time. A node has eight cards: a run on several of them asks for each. */
function asks(clusters) {
  const { hours, size, mode, cluster } = route.args;
  return { n: held().n ?? clamp(Math.round((+hours > 0 ? +hours : pref('spot_hours', 6)) * 2), 1, SPAN), size: +size > 0 ? SIZES.find((g) => g >= +size) || SIZES[SIZES.length - 1] : pref('spot_size', 1, SIZES),
    mode: KINDS.includes(mode) ? mode : pref('spot_mode', 'over', KINDS), cluster: clusters.some((c) => c.name === cluster) ? cluster : null };
}

/** Another size, or another end of such a job, is a step for Back. The step before it has to know the whole question, or nothing would change. */
function choose(name, value) {
  const { n, size, mode } = asks([]);
  setArgs({ hours: n / 2, size, mode }, true);
  setPref('spot_' + name, value);
  setArgs({ [name]: value });
}

let settles = 0;
/** The slider passes many lengths in a second, and a browser lets a page change its address only so often: it gets the one that stays. */
function onJob(n) {
  const here = window.location.hash;
  held().set({ n });
  clearTimeout(settles);
  settles = setTimeout(() => {
    const { size, mode } = asks([]);
    setPref('spot_hours', n / 2);
    if (window.location.hash === here) setArgs({ hours: n / 2, size, mode }, true);
    held().set({ n: null });
  }, 250);
}

/* ---------------------------------------------------------------- the answer */

const LENGTHS = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 40, 48];
const SAME = NEAR - 1;                   // averages that differ by less are the same for somebody who has to choose
const RARE = 10;                         // runs that came so far: what fewer of them did comes with a word of warning
const KEY = legend([{ name: '在排队', color: 'var(--ink-4)', shape: 'hollow' }, { name: '跑这个活', color: 'var(--m4)' }, { name: '没被收回', color: 'var(--m2)' }, { name: '被收回', color: 'var(--crit)', shape: 'taken' }]);

function odds(spot, ahead, { n, size, mode, cluster }) {
  const d = spot.data, f = ahead.data;
  // The figures rest on both answers, and would change under the eyes when the second one comes.
  const wait = !d && !spot.error ? spot : d && !f && !ahead.error ? ahead : null;
  if (wait) return h('section', { key: 'odds', class: 'panel is-lead s-odds' }, pending(wait, 572));
  const m = d ? memo('spot.lanes', [d, f, size, cluster], () => compared(d, f, size, cluster)) : null;
  if (!m || !m.base.length) return blind(d || state.snap, d ? null : spot.error, f, size, cluster);
  const { lanes, known, base } = m, a = memo('spot.advice', [m, n, mode], () => advise(base, n, mode)), lead = memo('spot.lead', [m], () => leadOf(base.map((l) => l.wait)));
  const st = local('spot.cells', { rows: 10 }), onRows = (rows) => st.set({ rows });
  return panel({ id: 'odds', class: classes('is-lead s-odds', lanes.length > 2 && 'is-many'), label: '新请求交到哪边', name: '一个活交到哪边', start: answer(m, a, n, size, mode, d),
    table: () => ({ head: ['要跑', ...known.flatMap((l) => ['一次跑完 %', '平均几小时跑完，从头再跑', '平均几小时跑完，能续跑'].map((x) => ({ text: `${l.short} ${x}`, num: true })))],
      rows: LENGTHS.map((c) => [lengthOf(c), ...known.flatMap((l) => [Math.round(l.course.once[c] * 100), hoursOf(l.course.mean.over[c]), hoursOf(l.course.mean.on[c])])]) }) },
  h('div', { class: 's-field' },
    h('div', { class: 's-job' }, h('span', null, '这个活'), sizePick(size, SIZES), h(JobStrip, { label: '这个活要跑多久', text: lengthOf(n), lead, job: n, cards: size, onJob })),
    lanes.map((l) => memo('spot.lane.' + l.name, [l, a, m, n, mode, lead], () => lane(l, a, known, n, mode, lead, l.name === cluster, onRows)))),
  known.length ? h('div', { class: 's-cells-key' }, h('span', null, `近 3 天的请求，按卡留了多久从长到短排，每行${st.rows > 10 ? '二' : ''}十分之一，一格半小时`), KEY) : null);
}
const hoursOf = (min) => isNum(min) ? Math.round(min / 6) / 10 : null;
const sizePick = (size, sizes) => pick({ label: '每个请求几张卡', value: size, options: sizes.map((g) => [g, num(g) + ' 张']), onChange: (v) => choose('size', +v) });

/** The clusters for such requests, the one that is meant first. known: those with a record, base: what the advice rests on: where nothing is known of
 *  that size, the requests for one card are the best hint. */
function compared(d, f, size, cluster) {
  const lanes = meantFirst(lanesOf(d, f, size), cluster), known = lanes.filter((l) => l.course);
  return { lanes, known, base: known.length ? known : lanesOf(d, f, 1).filter((l) => l.course) };
}
const meantFirst = (lanes, cluster) => lanes.sort((x, y) => (y.name === cluster) - (x.name === cluster));

/** The answer in large type, the figures it rests on, what else one should know, and what to write into the request. */
function answer(m, a, n, size, mode, d) {
  const { lanes, known, base } = m, l = a.best, only = lanes.length === 1, time = takes(l, n, mode), pair = a.near && [l, a.near].sort((x, y) => takes(x, n, mode) - takes(y, n, mode));
  const place = !pair ? join('交到', l.short) : lanes.length > 2 ? join('交到', join(pair[0].short + ' 或', pair[1].short)) : '交到哪边都差不多';
  // With one cluster there is nothing to choose: when it will be done says more.
  const say = !known.length ? (only ? '多久跑完' : '交到哪边') + '说不准' : !only ? place : time === Infinity ? '一周也跑不完' : join(n > l.course.known ? '最早' : '大约', about(time), '跑完');
  const start = only ? '' : '要跑 ', end = ' 的活，' + say;
  return h('div', { class: 's-answer' },
    h('h2', { class: classes(isLong(start + lengthOf(n) + end) && 'is-long') }, start, length(n), end),
    h('div', { class: 's-more' },
      why(known.length ? reasons(known, l, pair, only, n, mode) : [lanes.some((x) => x.n >= LEAST) ? `${num(size)} 张的请求大半还没等到卡` : lanes.some((x) => x.n === null) ? unknown(size) : `近 3 天 ${num(size)} 张的请求太少`]),
      h('div', { class: 's-mode' }, h('span', null, '被收回以后'), seg({ label: '卡被收回以后', value: mode, options: MODES, onChange: (v) => choose('mode', v) })),
      h('div', { class: 's-notes' }, note(known.length ? remarks(m, a, n, mode, d) : [`按 1 张的请求看，${only ? inWords(time) : place}`]), submit(pair || [l]))));
}
/** Whether a title is wider than the plate of a window of 1440 pixels, by an estimate that is a tenth too high for this type. */
const isLong = (text) => wide(text, 4) > 79;
/** The second line, in parts: one that has no room at the end is left out as a whole. */
const why = (parts) => h('p', { class: 's-why' }, parts.map((x) => x && h('span', null, x)));
/** The third line. Two sentences have their full stops, a single one has none. */
const note = (list, end) => { const said = list.filter(Boolean); return said.length ? h('p', null, said.length > 1 ? said.join('。') + '。' : said, end) : null; };
/** The platform and its command line want the name of the cluster in full. */
const submit = (lanes) => h('p', { class: 's-submit' }, '在平台网页上交，或者用 sco，集群填 ', lanes.map((l, i) => [i ? ' 或 ' : null, h('button', { key: l.name, type: 'button', class: 'copy', title: '复制集群名', onclick: () => copyText(l.name, '已复制集群名') }, h('span', { class: 'mono' }, l.name), icon('copy'))]));

const UNIT = { 分钟: 1, 小时: 60, 天: 1440 };
/** An average as it is written: {text: [figure, unit], min: what the written figure stands for, whole: it has no decimal}. Two of them are compared by what
 *  is written, so that everybody can check it. */
function written(min) {
  const hours = Math.round(min / 6) / 10, text = min >= 59.5 && hours < 24 ? [num(hours, 1, true), '小时'] : spanParts(min);
  return { text, min: +text[0] * UNIT[text[1]], whole: text[1] === '小时' && hours >= 24 };
}
const inWords = (min, least) => min === Infinity ? '平均一周也跑不完' : join('平均' + (least ? '至少' : ''), written(min).text.join(' ')) + '跑完';

function reasons(known, l, pair, only, n, mode) {
  const time = (x) => takes(x, n, mode), least = (x) => n > x.course.known, full = (x) => inWords(time(x), least(x));
  if (only) return [`一般等 ${spanMin(l.wait.p50)}`, `，${chance(l, n)}`];
  if (!pair) return [full(l), against(known, l, n, mode), `，${chance(l, n)}`];
  return time(l) === Infinity ? ['平均都要一周以上'] : [`${pair[0].short} ${full(pair[0])}`, `，${join(pair[1].short, least(pair[1]) ? '至少' : '', written(time(pair[1])).text.join(' '))}`];
}

/** How much sooner that is than in the next best cluster. Of one that is quicker the remark tells why it is not the answer. */
function against(known, best, n, mode) {
  const time = takes(best, n, mode), [next] = known.filter((l) => l !== best && takes(l, n, mode) < Infinity).sort((a, b) => takes(a, n, mode) - takes(b, n, mode)), more = next ? takes(next, n, mode) : null;
  if (!next || more < time * (1 - SAME)) return null;
  const least = n > next.course.known && n <= best.course.known;
  return '，' + (more < time * (1 + SAME) ? join('和', next.short, '差不多') : join('比', next.short, least ? '至少快' : '快') + less(time, more, least));
}
/** The difference of two times as they are written. Two figures of one kind can be subtracted at a glance; of others it is no finer than the coarser one. */
function less(time, more, least) {
  const [a, b] = [written(time), written(more)], [, unit] = b.text, by = b.min - a.min;
  return a.text[1] === unit && !b.whole ? ` ${num(by / UNIT[unit], 1)} ${unit}` : `${least ? '' : '约'} ${spanMin(by < 120 ? by : Math.round(by / 60) * 60)}`;
}

/** What else one should know, in two sentences at most. First what holds for the answer: how thin or how short the record is, which of two equal clusters is
 *  the steadier one, at what length another one is better, or from what length on a job is hardly ever done in one go. Then what is going on: that
 *  a cluster takes cards back, above all where it would be the quicker one, or that there is nothing to compare with. */
function remarks({ lanes, known }, { best, near, turn }, n, mode, d) {
  const there = (l) => lanes.length > 1 ? `${join('在', l.short)}，` : '', half = best.course.once.findIndex((v) => v < 0.5), young = [best, near].find((l) => l && n > l.course.known), rare = known.find((l) => n <= l.course.known && l.course.seen[n] < RARE), steady = near && [best, near].sort((x, y) => y.course.once[n] - x.course.once[n]);
  const own = thin(known) || (young && `${there(young)}还没有卡跑满 ${lengthOf(n)}，最久的跑了 ${lengthOf(young.course.known)}`)
    || (rare && `${rare.short} 跑到 ${lengthOf(n)}的任务只有 ${num(rare.course.seen[n])} 个，先当参考`)
    || (steady && steady[0].course.once[n] - steady[1].course.once[n] > 0.1 && `${steady[0].short} 更稳：${chance(steady[0], n)}，${steady[1].short} ${pctText(steady[1].course.once[n] * 100)}`)
    || (turn && !(turn.lane && isStorming(turn.lane)) && `${turn.to ? lengthOf(turn.to) + '以内' : lengthOf(turn.from) + '以上'}的活，${turn.lane ? join('交到', turn.lane.short) : '交到哪边都差不多'}`)
    || (half > 1 && mode === 'over' && `${there(best)}长于 ${lengthOf(half - 1)}的活一半以上${known.length > 1 ? '也' : ''}会中途被收回`);
  const taking = known.filter(isStorming).sort((x, y) => (y === best) - (x === best)), quick = taking.find((l) => takes(l, n, mode) < takes(best, n, mode) * (1 - SAME)), silent = lanes.filter((l) => !l.course);
  // Without the first of these the figures below would speak against the answer.
  const other = quick ? `${quick.short} 平时更快，但${storm(quick, d)}` : taking.length ? `${taking[0].short} ${storm(taking[0], d)}${taking.length > 1 ? `，${taking.slice(1).map((l) => l.short).join('、')} 也在回收` : ''}`
    : silent.length ? `${silent.map((l) => l.short).join('、')} ${silent.length > 1 ? '的记录太少' : silent[0].n < LEAST ? '这么大的请求太少' : isNum(silent[0].wait.p50) ? '开跑过的卡太少' : '的请求大半还没等到卡'}，没法比` : null;
  return [own, other];
}

/** What the figures of a cluster rest on, where that is little: the smaller one of its two records. It stands beside the name of the cluster. */
const basis = (l) => l.runs < l.n ? `开跑过 ${num(l.runs)} 个任务` : `${num(l.n)} 个请求`;
function thin(known) {
  const few = known.filter((l) => l.few), [l] = few, size = l && num(l.size);
  return !l ? null : `${few.length > 1 ? `近 3 天 ${size} 张的请求不多` : l.runs < l.n ? `${l.short} 近 3 天只${basis(l)}` : `${l.short} 近 3 天只有 ${num(l.n)} 个 ${size} 张的请求`}，先当参考`;
}

function storm(l, d) {
  const w = wavesOf(d.waves.filter((x) => x.cluster === l.name), true).pop();
  return '正在回收' + (w ? `，${ago(w.t_end)}收回了 ${num(w.gpus)} 张` : '');
}

/** The length as a word of the sentence. Pressed, it is a field: "3", "1.5 小时" and "90 分" are understood. */
function length(n) {
  const st = local('spot.length', { text: null, wrong: false }), shut = () => st.set({ text: null, wrong: false });
  if (st.text === null) return h('button', { key: 'said', type: 'button', class: 's-length', 'aria-label': `要跑 ${lengthOf(n)}，改时长`, onclick: () => st.set({ text: lengthOf(n) }) }, lengthOf(n));
  const back = () => { shut(); after(() => { const b = document.querySelector('.s-length'); if (b) b.focus(); }); };
  function key(e) {
    if (composing(e)) return;
    const c = columnsOf(st.text), step = { ArrowUp: 1, ArrowDown: -1 }[e.key];
    if (e.key === 'Escape') { e.stopPropagation(); back(); } else if (e.key === 'Enter') { if (c) { onJob(c); back(); } else st.set({ wrong: true }); } else if (step && c) { e.preventDefault(); onJob(clamp(c + step, 1, SPAN)); st.set({ text: lengthOf(clamp(c + step, 1, SPAN)) }); }
  }
  return h('input', { key: 'typed', type: 'text', class: classes('s-length', st.wrong && 'is-wrong'), 'aria-label': '要跑多久，默认是小时', 'aria-invalid': st.wrong ? 'true' : null, autocomplete: 'off', spellcheck: 'false',
    value: st.text, style: { width: wide(st.text || '6', 4) + 1 + 'rem' }, ref: (node) => { node.focus(); node.select(); }, onkeydown: key, oninput: (e) => st.set({ text: e.target.value, wrong: false }),
    onblur: () => { const c = st.text !== null && columnsOf(st.text); if (c) onJob(c); shut(); } });
}

/** What was typed as half hours, or null. A figure without a unit are hours. */
function columnsOf(text) {
  const m = /^(\d*\.?\d+)\s*(分|分钟|m|min|小时|时|h)?$/i.exec(text.normalize('NFKC').trim());
  return m && +m[1] > 0 ? clamp(Math.round(/^[分m]/i.test(m[2] || '') ? m[1] / 30 : m[1] * 2), 1, SPAN) : null;
}

/* ------------------------------------------------------------- the clusters */

const STUCK = '大半的请求还没等到卡', unknown = (size) => `${num(size)} 张的请求要等多久说不准`;
/** Why there are no figures for a cluster. */
const silence = ({ n, runs, size, wait }) => n === null ? unknown(size) : !n ? `近 3 天没有 ${num(size)} 张的请求` : n < LEAST ? `近 3 天只有 ${num(n)} 个 ${num(size)} 张的请求，说不准`
  : !isNum(wait.p50) ? STUCK + '，说不准要等多久' : runs ? `近 3 天只开跑过 ${num(runs)} 个任务，说不准能留多久` : '近 3 天没有任务开跑，说不准能留多久';

function lane(l, a, known, n, mode, lead, meant, onRows) {
  const k = l.course, best = l === a.best || l === a.near;
  return h('section', { key: l.name, class: classes('s-lane', best && 'is-best', meant && 'is-meant', !k && 'is-silent'), 'aria-label': l.short }, who(l, mood(l.c), [(l.c.mood === 'easy' || l.c.mood === 'hard') && thanOf(l.c) ? '，' + thanOf(l.c) : null, k && l.few ? '，' + basis(l) : null]), k ? figures(l, n, mode) : null,
    h('div', { class: 's-cells' }, k ? h(OddsChart, { label: `${l.short}：${chance(l, n)}，24 小时里平均跑 ${num(l.day, 1, true)} 小时`, lead, job: n, wait: l.wait, once: k.once, known: k.known, best, few: l.few, tip: (c) => columnTip(l, c, known), onJob, onRows }) : h('p', null, silence(l))));
}

/** The name of a cluster above its cells, how it behaves, and how many requests that rests on where they are few. */
const who = (l, sign, count) => h('div', { class: 's-who' }, h('a', { class: 's-name', href: '#clusters?cluster=' + encodeURIComponent(l.name), title: l.name }, l.short), sign ? h('span', null, sign, count) : null);

/** What the record says of such jobs there, read from the words to the figure. The first two are the same for all lengths, the last one decides. */
function figures(l, n, mode) {
  const k = l.course, beyond = n > k.known, mean = k.mean[mode][n], late = k.late(mode, n);
  return [
    fig('一般等', spanParts(l.wait.p50), () => waitTip(l)),
    fig('交了以后的 24 小时里', [num(l.day, 1, true), '小时在跑', '约'], () => ({ title: `${l.short}，交了以后的 24 小时里`, note: `平均约 ${num(l.day, 1, true)} 小时在跑：排队的时间不算，被收回了就马上再交一次` })),
    fig('一次跑完，中途没被收回', [pct(k.once[n] * 100), '%', beyond && '最多'], () => ({ title: `${l.short}，一次跑完的`, rows: [...new Set([2, 6, 12, 24, 48, n])].sort((x, y) => x - y).filter((c) => c <= k.known).map((c) => ({ name: `跑 ${lengthOf(c)}的活`, value: pctText(k.once[c] * 100), dim: c !== n })), foot: restsOn(l, n) })),
    fig('从交到跑完，平均', isNum(mean) ? [...written(mean).text, beyond && '至少'] : ['>1', '周'], () => ({ title: `跑 ${lengthOf(n)}的活，从交到跑完`, rows: MODES.map(([key, name]) => ({ name: `被收回以后${name}，平均`, value: isNum(k.mean[key][n]) ? written(k.mean[key][n]).text.join(' ') : '一周以上', dim: key !== mode })),
      foot: isNum(late) ? `十次有八次在 ${written(late).text.join(' ')}内跑完` : '等和重跑都在里面' }), 'is-main'),
  ];
}
const fig = (name, [value, unit, pre], tip, cls) => h('div', { key: name, class: classes('s-fig', cls), ...told(tip) }, h('span', null, name), h('p', null, pre ? h('small', null, pre) : null, h('b', { class: 'num' }, value), h('small', null, unit)));

/** `since`: over which time, where it is not the usual one; `size`: of how many cards, where that is known. */
const waitTip = ({ short, wait, n, soon, size, since = '近 3 天' }) => ({ title: `${short}，${size ? num(size) + ' 张的' : ''}请求等多久`, rows: [['一半等', wait.p50], ['八成等', wait.p80]].filter((r) => isNum(r[1])).map(([name, v]) => ({ name, value: spanMin(v) + '以内' })),
  note: isNum(soon) ? `${join('现在交，约', at(soon))} 开跑` : null, foot: `${since}的 ${num(n)} 个请求` });

/** What the record says about one column: how long such requests waited, or how many cards were not taken back by its end. */
function columnTip(l, c, known) {
  if (c < 0) return waitTip(l);
  return { title: `开跑 ${lengthOf(c + 1)}后没被收回的`, note: `${join('现在交，约', at(l.soon + (c + 1) * 30))} 跑到这里`,
    rows: known.map((x) => ({ name: x.short, value: `${c >= x.course.known ? '最多 ' : ''}${pctText(x.course.once[c + 1] * 100)}`, dim: x !== l, color: x === l ? 'var(--ink)' : 'var(--strip)' })),
    foot: c >= l.course.known ? `还没有卡跑过这么久，最久的跑了 ${lengthOf(l.course.known)}` : `${restsOn(l, c + 1)}，自己跑完的不算` };
}

/** How many runs a share rests on: those that came as far as `c` columns, where the record knows them. Hardly any of three days get very far, so
 *  that is told by the runs of two weeks. */
function restsOn({ c: { survival }, course, runs }, c) {
  const n = c <= course.known ? course.seen[c] : null;
  return isNum(n) ? `按近 ${isNum(survival.tail_min) && c * 30 >= survival.tail_min ? 14 : 3} 天跑到 ${lengthOf(c)}的 ${num(n)} 个任务算` : `按近 3 天开跑的 ${num(runs)} 个任务算`;
}

/* ------------------------------------------------ nothing on record of the runs */

const again = () => renew('/api/spot');
const nothing = (title, note) => h('section', { key: 'odds', class: 'panel is-lead s-odds' }, sockets(title, { note, action: { text: '看集群', run: () => go('clusters') } }));

/** Without any record of how long cards stay the page still says where the queue is shorter, by what everybody waits: in the last three
 *  days where that is known, for requests of every size, else in the last hours, which the snapshot knows. */
function blind(d, error, f, size, cluster) {
  const by = (g) => memo('spot.waits.' + g, [d, f, cluster], () => meantFirst(lanesOf(d, f, g), cluster)), sizes = SIZES.filter((g) => by(g).some((l) => isNum(l.wait.p50))), g = sizes.includes(size) ? size : sizes[0] || 1;
  if (!sizes.length && by(g).some((l) => l.n >= LEAST)) return nothing(STUCK, '近 3 天交的请求开跑的不到一半，说不准要等多久');
  const m = memo('spot.queues', [state.snap, by(g)], () => queues(by(g)));
  if (!m.lanes.length) return error ? h('section', { key: 'odds', class: 'panel is-lead s-odds' }, pending({ error }, 0, again)) : nothing('还没有开跑的记录', '有了以后，这里比较哪边等得短，哪边留得久');
  const fits = (l) => m.best.includes(l), within = ([value, unit]) => [value, unit + '以内'];
  return h('section', { key: 'odds', class: 'panel is-lead s-odds is-blind' }, soonest(m, error, sizes.length > 1 ? h('div', { class: 's-mode' }, h('span', null, '每个请求'), sizePick(g, sizes)) : null),
    h('div', { class: 's-field' }, m.lanes.map((l) => h('section', { key: l.name, class: classes('s-lane', fits(l) && 'is-best', l.name === cluster && 'is-meant'), 'aria-label': l.short }, who(l),
      isNum(l.wait.p80) ? fig('八成等', within(spanParts(l.wait.p80)), () => waitTip(l)) : null, fig('一般等', spanParts(l.wait.p50), () => waitTip(l), 'is-main'),
      h('div', { class: 's-cells' }, h(WaitChart, { label: `${l.short}：一半的请求等 ${spanMin(l.wait.p50)}以内`, wait: l.wait, scale: m.scale, best: fits(l), tip: (c) => soonTip(m, c) }))))),
    h('div', { class: 's-cells-key' }, h('span', null, `${m.lanes[0].since}的请求，按等了多久从短到长排，每行十分之一，一格 ${spanMin(m.scale.step)}`), legend([{ name: '在排队', color: 'var(--ink-3)', shape: 'hollow' }, { name: '开跑', color: 'var(--m4)' }])));
}

/** Where a request starts soonest, in the words and the places of the answer above. */
function soonest({ best, next }, error, choice) {
  const [first, equal] = best, { short, wait: { p50 } } = first, say = equal ? '交到哪边都差不多' : next ? join('交到', short) + '，开跑更快' : join('现在交，约', at(p50)) + ' 开跑';
  return h('div', { class: 's-answer' },
    h('h2', { class: classes(isLong(say) && 'is-long') }, say),
    h('div', { class: 's-more' },
      why(equal ? [`${short} 一半的请求等 ${spanMin(p50)}以内`, `，${equal.short} ${spanMin(equal.wait.p50)}`] : [`一半的请求等 ${spanMin(p50)}以内`, next && `，${join('比', next.short, '少')}${less(p50, next.wait.p50)}`]), choice,
      h('div', { class: 's-notes' }, note([error ? '回收的记录读不到，说不准一张卡能用多久' : '有了开跑的记录以后，这里会说多久跑完、会不会被收回'], error && !saidAbove(error.message) ? button('再试一次', again, { quiet: true }) : null), submit(best))));
}

/** The clusters with what is known of the waits there, on one scale. best: the quickest, and another one that is about as quick, next: the
 *  one after the quickest. */
function queues(all) {
  const lanes = all.map((l) => {
    if (isNum(l.wait.p50)) return Object.assign({ since: '近 3 天' }, l);
    const { wait_recent: w } = state.snap.clusters.find((c) => c.name === l.name) || {};
    return w && isNum(w.p50) ? { name: l.name, short: l.short, wait: { p50: w.p50, p90: w.p90 }, n: w.n, since: `近 ${num(w.hours)} 小时` } : null;
  }).filter(Boolean);
  const [first, next] = lanes.slice().sort((x, y) => x.wait.p50 - y.wait.p50), near = next && next.wait.p50 - first.wait.p50 < Math.max(5, next.wait.p50 * 0.1);
  return { lanes, next, best: near ? [first, next] : [first], scale: first ? scaleOf(lanes.map((l) => l.wait)) : null };
}

/** How many of the requests that are made now will have started by the end of a column, on every cluster. */
function soonTip({ lanes, scale }, c) {
  const minutes = (c + 1) * scale.step;
  return { title: `${join('现在交，到', at(minutes))} 开跑的`, rows: lanes.map((l) => ({ name: l.short, value: pctText((1 - stillOf(l.wait)(minutes)) * 100) })), foot: `等 ${spanMin(minutes)}以内` };
}

/* ------------------------------------------------------------------ the queue */

const FEW = 7;                           // requests that are told in words
const SOME = 20;                         // requests a forecast rests on at least
const ROOMY = 50;                        // rows of one card, names included, that have room enough for them
const SPANS = [60, 90, 120, 180, 240, 360, 480, 720, 1080, 1440], MARKS = [15, 30, 60, 120, 240, 480, 960];   // minutes

const byStart = (a, b) => (a.p50 ?? Infinity) - (b.p50 ?? Infinity) || b.waited - a.waited;
const byProject = (a, b) => bySlot(a.project, b.project) || byStart(a, b);

/** The queue as rows on one axis, by cluster. A queue that has room for the names goes by the time of the start, a long one by project and
 *  then by the start. Without any forecast there is hardly an axis to the right of now. */
function queueOf(list, forecasts) {
  const t = now(), eta = new Map(forecasts), of = (own) => supply(own.map((r) => r.q), eta);
  // What is starting has its card and runs within moments; the forecast has no figures for it.
  for (const q of list) if (q.of.phase === 'starting') eta.set(q.key, { p20: 1, p50: 2, p80: 5, n: SOME });
  const rows = list.map((q) => {
    const e = eta.get(q.key) || {}, p = project(q.project);
    const r = { key: q.key, cards: q.gpus, waited: Math.max(0, (t - q.of.created) / 60), p20: e.p20, p50: e.p50, p80: e.p80, known: e.n || 0, color: p.color, name: q.title, cluster: q.cluster, project: p, q, starting: q.of.phase === 'starting' };
    return Object.assign(r, { late: !r.starting && isLate(q.of) });
  });
  const ends = rows.map((r) => r.p80 ?? r.p50).filter(isNum).sort((a, b) => a - b), seen = ends.length > 0, oldest = Math.max(15, ...rows.map((r) => r.waited)), tight = sum(rows, (r) => heightIn(r.cards, true)) > ROOMY;
  const future = seen ? SPANS.find((s) => s >= ends[Math.floor(ends.length * 0.95)]) || 1440 : oldest * 0.08, past = seen ? clamp(oldest * 1.08, future * 0.3, future * 0.5) : oldest * 1.08;
  const names = [...new Set(rows.map((r) => r.cluster))].sort((a, b) => isDebug(a) - isDebug(b) || (a < b ? -1 : 1)), all = of(rows);
  const groups = names.map((name) => { const own = rows.filter((r) => r.cluster === name).sort(tight ? byProject : byStart); return { name, short: clusterShort(name), rows: own, asks: asked(own.map((r) => r.q)), s: of(own), projects: new Set(own.map((r) => r.project)).size }; });
  const hours = timeTicks(t - past * 60, t + future * 60, 6, 1).map((k) => ({ text: k.text, day: k.day, at: (k.t - t) / 60 }));
  return { rows, groups, future, past, oldest, tight, seen, hours, all, asks: asked(list), marks: seen ? [...MARKS.filter((m) => m <= future * 0.8 && m >= future / 8), future] : [],
    points: all ? Array.from({ length: 49 }, (_, i) => [future * i / 48, all.upTo(future * i / 48)[0]]) : null, projects: [...new Map(rows.map((r) => [r.project.id, r.project])).values()].sort(bySlot) };
}

function queueing(list, spot, ahead) {
  const few = list.length <= FEW;
  // Without a forecast the queue is still worth seeing: who waits, and for how long.
  const f = ahead.data || (ahead.error ? { jobs: [] } : null);
  if (!f) return panel({ id: 'queue', class: 's-queue', title: '排队', picture: false }, pending(ahead, 200));
  const m = memo('spot.queue', [list, f, spot.data], () => queueOf(list, ahead.eta));
  return panel({ id: 'queue', class: classes('s-queue', few ? 'is-told' : m.tight && 'is-tight'), name: '排队', label: '排队',
    table: () => ({ head: ['任务', '项目', '集群', { text: '卡', num: true }, { text: '等了几分钟', num: true }, '两成可能', '一半可能', '八成可能'], rows: m.groups.flatMap((g) => g.rows).map((r) => [r.name, r.project.name, clusterShort(r.cluster), r.cards, Math.round(r.waited), ...[r.p20, r.p50, r.p80].map((v) => r.starting ? '启动中' : isNum(v) ? stamp(now() + v * 60) : null)]) }),
  }, memo('spot.rows', [m, ahead.error], () => few ? handful(m, ahead.error) : crowd(m, ahead.error)));
}

/** The queue in one figure, and what it is likely to bring first: at the first mark of the curve by which a third of it is there. */
function summary(m, error, width) {
  const { cards, slices } = m.asks, open = m.all ? cards - m.all.known : 0, first = m.all && m.marks.find((x) => m.all.upTo(x)[0] >= m.all.known / 3);
  const say = first ? `${spanMin(first)}内约 ${num(m.all.upTo(first)[0])} 张开跑` : m.seen ? null : error ? '等待的记录读不到，说不准多久开跑' : '什么时候开跑说不准';
  return h('div', { key: 'sum', class: 's-sum', style: width ? { width } : null }, cards || !slices ? figure(num(cards), slices ? `张和 ${num(slices)} 份 MIG 在排队` : '张在排队') : figure(num(slices), '份 MIG 在排队'),
    say && (m.rows.length > 2 || !m.seen) ? h('p', { class: 's-soon' }, say) : null,
    m.rows.length > FEW ? h('p', null, open ? h('span', null, `另 ${num(open)} 张说不准，`) : null, h('span', null, `最久的等了 ${spanMin(m.oldest)}`)) : null);
}

const openOne = (r) => openRun(r.q.of, document.activeElement);

function crowd(m, error) {
  const left = m.tight ? 8.6 : 0, right = m.seen ? 4 : 0, axis = { past: m.past, future: m.future, left, right }, share = m.past / (m.past + m.future);
  // In a small window the page scrolls and the rows keep a height at which they can be told apart.
  const high = (r) => heightIn(r.cards, !m.tight), row = clamp(66 / sum(m.rows, high), m.tight ? 0.7 : 1.1, 2.7) + 'rem';
  return [
    h('div', { key: 'top', class: 's-top' }, summary(m, error, m.tight && m.points && `calc(${left}rem + (100% - ${left + right}rem) * ${share.toFixed(3)})`),
      m.points ? h('div', { key: 'due', class: 's-due' }, h(DueChart, { ...axis, marks: m.marks, label: `大约 ${m.marks.map((x) => `${spanMin(x)}内开跑 ${num(m.all.upTo(x)[0])} 张`).join('，')}`, height: 'fill', points: m.points, most: m.asks.cards, tip: (x) => dueTip(m, x) })) : null),
    m.groups.map((g) => h('div', { key: g.name, class: 's-group', style: { '--n': sum(g.rows, high), '--row': row, '--names': m.tight ? g.projects : 0 } },
      h('div', { class: 's-group-head' }, h('b', null, g.short), h('span', null, g.asks.text), g.s ? h('span', null, '约几点开跑') : null),
      h('div', { class: 's-tray' }, h(AheadChart, { ...axis, ticks: m.hours.map((k) => k.at), named: !m.tight, label: `${g.short} 排着 ${num(g.rows.length)} 个请求`, height: 'fill', rows: g.rows, tip: rowTip, onPick: openOne })))),
    clockLine(m, left, right),
    m.tight ? null : legend(m.projects.map((p) => ({ id: p.id, name: p.name, color: p.color, shape: 'hollow' })), { class: 's-key' })];
}

const handful = (m, error) => [summary(m, error), m.rows.slice().sort(byStart).map((r) => request(r, m)), clockLine(m, 0, 0)];

/** One of a few requests, in words above its line. */
function request(r, m) {
  const [time, date] = isNum(r.p50) ? at(r.p50).split(' ').reverse() : [];
  return h('div', { key: r.key, class: 's-request', style: { '--cards': r.cards } },
    h('button', { type: 'button', class: 's-request-name', onclick: (e) => openRun(r.q.of, e.currentTarget) }, swatch(r.color, true), h('b', null, longName(r.name))),
    h('span', { class: 's-request-at' }, r.starting ? h('b', null, '启动中') : time ? [date ? join('约', date) : '约', ' ', h('b', { class: 'num' }, time), ' 开跑'] : m.seen && '什么时候开跑说不准'),
    h('p', { class: 's-request-note' }, h('span', null, `${clusterShort(r.cluster)} · ${asked([r.q]).text} · 等了 ${spanMin(r.waited)}${r.late ? '，比平时久' : ''}`), isNum(r.p80) && !r.starting ? h('span', null, '八成可能' + before(r.p80)) : null),
    h('div', { class: 's-tray' }, h(AheadChart, { past: m.past, future: m.future, ticks: m.hours.map((k) => k.at), label: `${r.name} 等了 ${spanMin(r.waited)}` + (r.starting ? '，启动中' : isNum(r.p50) ? `，${join('约', at(r.p50))} 开跑` : ''), height: 'fill', rows: [r], tip: () => rowTip(r), onPick: openOne })));
}

/** The times below the lines, each under its hairline. One that has no room beside 现在 is left out. */
function clockLine(m, left, right) {
  const all = m.past + m.future, here = m.past / all, put = (x, text, cls) => h('span', { key: text + x.toFixed(3), class: cls, style: { left: x * 100 + '%' } }, text);
  return h('div', { key: 'clock', class: 's-clock', style: { margin: `0 ${right + .8}rem 0 ${left + .8}rem` } }, put(here, '现在', 'is-now'),
    m.hours.map((k) => [(k.at + m.past) / all, k]).filter(([x]) => x > 0.03 && x < 0.97 && Math.abs(x - here) > 0.11).map(([x, k]) => put(x, k.text, k.day && 'is-day')));
}

function dueTip(m, x) {
  const [likely, sure] = m.all.upTo(x);
  return { title: `${join('到', at(x))}，约开跑 ${num(likely)} 张`, at: now() + x * 60, rows: [{ name: '八成可能至少', value: num(sure) + ' 张' }, ...m.groups.map((g) => ({ color: 'var(--ink-3)', shape: 'hollow', name: g.short, value: `${num(g.s ? g.s.upTo(x)[0] : 0)} / ${num(g.asks.cards)} 张` }))] };
}

function rowTip(r) {
  const box = requestTip(r.q, r);
  if (!isNum(r.p50)) box.appendChild(el('div', { class: 'tip-foot' }, r.late ? '等得比别的请求都久，说不准还要多久' : (r.known < SOME ? '这么大的请求太少' : STUCK) + '，说不准多久开跑'));
  else if (r.late) box.appendChild(el('div', { class: 'tip-foot is-warn' }, '它等得比八成的请求都久'));
  return box;
}

/* ---------------------------------------------------- given out and taken back */

function rhythm(spot) {
  const o = { id: 'rhythm', class: 's-rhythm', title: '近 3 天' }, wait = pending(spot, 200), d = spot.data;
  if (wait) return panel(Object.assign(o, { picture: false }), wait);
  const list = computing(d).filter(isBusy), others = list.some((c) => c.hourly.some((r) => r[1] > r[4] || r[3] > r[5])), waves = wavesOf(d.waves).length;
  return panel(Object.assign(o, { name: '近 3 天开跑和回收', end: legend([others && { name: '我的', color: 'var(--ink)' }, others && { name: '别人的', color: 'var(--strip)' }, waves && { name: '回收潮，收回我的张数', color: 'var(--crit)', shape: 'mark' }]),
    table: () => ({ head: ['时间', ...list.flatMap((c) => ['开跑', '我开跑的', '被收回', '我被收回的', '这时交的一半等几分钟以内'].map((x) => ({ text: clusterShort(c.name) + ' ' + x, num: true })))], rows: list[0].hourly.map((r, i) => [stamp(r[0]), ...list.flatMap((c) => [1, 4, 3, 5, 6].map((k) => (c.hourly[i] || [])[k]))]) }),
  }), memo('spot.rhythm', [d], () => {
    const all = wavesOf(d.waves, true), mine = wavesOf(d.waves), of = (some, c) => some.filter((w) => w.cluster === c.name), scales = scalesOf(list), aside = scales.map((s) => `${num(Math.max(s.up, s.down))} 张`);
    return h('div', { class: 's-beats' }, list.map((c, i) => beat(c, { ...scales[i], flags: mine.length > 0, aside }, of(all, c), of(mine, c), i === list.length - 1)));
  }));
}

/** The highest bars, up and down. Clusters with about the same traffic share them; one with far less gets its own, or its bars would be specks. */
function scalesOf(list) {
  const most = (some, i) => Math.max(1, ...some.flatMap((c) => c.hourly.map((r) => r[i]))), of = (some) => ({ up: most(some, 1), down: most(some, 3) }), all = of(list);
  return list.map((c) => { const own = of([c]); return own.up + own.down < (all.up + all.down) / 2 ? own : all; });
}

function beat(c, scale, all, mine, axis) {
  const name = clusterShort(c.name), total = (i) => num(sum(c.hourly, (r) => r[i]));
  return h('div', { key: c.name, class: 's-beat' },
    said(name, ...toll(all, mine)),
    h('div', { class: 'fill' }, h(BeatChart, { label: `${name} 近 3 天开跑 ${total(1)} 张，被收回 ${total(3)} 张`, height: 'fill', rows: c.hourly.map((r) => [r[0], r[4], r[1] - r[4], r[5], r[3] - r[5], r[6], r[7]]), ...scale, axis, waves: mine,
      tip: beatTip, waveTip, onWave: openWave, onPick: (t) => go('timeline', { from: Math.round(t - HOUR), to: Math.round(Math.min(now(), t + HOUR)) }) })));
}

/** The name of a cluster and one sentence in two parts, of which the second one goes where there is no room for it. */
const said = (name, first, rest) => h('div', { class: 's-beat-head' }, h('b', null, name), h('p', null, h('span', null, first), rest ? h('span', null, '，' + rest) : null));

/** How often cards were taken back there, how often mine were among them, and how many of mine at once: these are the flags. */
function toll(all, mine) {
  if (!all.length) return ['没有回收潮'];
  const most = (list) => num(Math.max(...list.map((w) => w.n)));
  return [`${num(all.length)} 次回收潮`, !mine.length ? `没有我的，最多一次 ${most(all)} 张` : `${mine.length === all.length ? '次次' : num(mine.length) + ' 次'}有我的，最多一次 ${most(mine)} 张`];
}

/** One hour. `half`: the minutes in which half of the `n` requests for one card made in it started, null where they are too few or most still wait. */
const beatTip = ([t, mine, rest, gone, others, half, n]) => ({ title: `${when(t)} 到 ${clock(t + HOUR)}`, at: t, rows: [{ color: 'var(--ink)', name: '我的', value: `开跑 ${num(mine)}，被收回 ${num(gone)}` }, rest || others ? { color: 'var(--strip)', name: '别人的', value: `开跑 ${num(rest)}，被收回 ${num(others)}`, dim: true } : null, isNum(half) ? { name: `这时交的 ${num(n)} 个，一半等`, value: spanMin(half) + '以内' } : null], foot: '点开看时间线' });

/* ------------------------------------------------------------ hours of the day */

const DAY = 24, THIN = 5;                // requests in an hour of the day; fewer say little about it
const LIKE = 1.35;                       // waits that differ less are as good as each other
const WORTH = 15;                        // minutes: for less nobody asks at another hour

/** The 24 hours of the day from the hour `from` on, with the wait that half of the requests made in each did not exceed. */
const dayFrom = (record, from) => Array.from({ length: DAY }, (_, i) => { const hour = (from + i) % DAY, [, value, n] = record.find((r) => r[0] === hour) || [hour, null, 0]; return { hour, value, n, few: n < THIN, best: false }; });

/** The stretch of the day in which the wait is shortest: the best hour, and those before and after it that are about as good. It has to
 *  rest on enough requests: {hours, from: its first hour, value: the wait in it, rows}, or null. */
function stretch(rows) {
  const usable = (r) => isNum(r.value) && !r.few, mean = (list) => sum(list, (r) => r.value * r.n) / sum(list, (r) => r.n);
  for (const top of rows.filter(usable).sort((a, b) => a.value - b.value)) {
    const list = [top], i = rows.indexOf(top), beside = (k) => rows[(k + DAY) % DAY], good = (r) => usable(r) && !list.includes(r) && r.value <= Math.max(5, mean(list)) * LIKE;
    let a = i, b = i;
    for (;;) {
      const [l, r] = [beside(a - 1), beside(b + 1)];
      if (good(l) && !(good(r) && r.value < l.value)) { list.unshift(l); a--; } else if (good(r)) { list.push(r); b++; } else break;
    }
    if (sum(list, (r) => r.n) >= ENOUGH) return { hours: list.length, from: list[0].hour, value: mean(list), rows: list };
  }
  return null;
}

/** "17 点到 24 点", "22 点到次日 2 点", "20 点前后". */
function stretchText({ from, hours }) {
  const to = (from + hours) % DAY;
  return hours === 1 ? `${from} 点前后` : `${from} 点到${to && to < from ? '次日' : ''} ${to || DAY} 点`;
}

/** When to ask on that cluster: {say: in two parts, hours: the rows of the hours it names}. `ref`: the wait to compare with, `lately`: whether
 *  it is that of the last three hours. */
function timing(rows, best, ref, lately) {
  if (!best) return { say: ['记录还不够'], hours: [] };
  const wait = spanMin(best.value), less = isNum(ref) ? ref - best.value : 0;
  if (best.hours >= DAY / 2) return { say: ['几点交都差不多', `等 ${wait}`], hours: [] };
  if (!isNum(ref)) return { say: [`${stretchText(best)}最快`, `等 ${wait}`], hours: best.rows };
  if (best.rows.includes(rows[0]) && (!lately || ref <= best.value * LIKE)) return { say: [`现在交就行，${stretchText(best)}都快`, `等 ${wait}`], hours: best.rows };
  if (less < Math.max(WORTH, ref * 0.2)) return { say: ['现在交就行', '别的钟点也快不了多少'], hours: [] };
  return { say: [`${stretchText(best)}最快，比${lately ? '现在' : '平时'}少等 ${spanMin(less)}`, `只等 ${wait}`], hours: best.rows };
}

/** Every cluster with its day, and the axis they share: in hours, or in minutes where nobody waits long. records: [{name, record: [[hour, minutes, how
 *  many]], now, usual}], the last two the wait to compare with: that of the last three hours, or of the last three days where nothing started lately. */
function daysOf(records, from) {
  const list = records.filter((c) => c.record.some((r) => r[2])).map((c) => {
    const rows = dayFrom(c.record, from), lately = isNum(c.now), ref = lately ? c.now : c.usual, { say, hours } = timing(rows, stretch(rows), ref, lately);
    for (const r of hours) r.best = true;
    return { name: clusterShort(c.name), rows, n: sum(rows, (r) => r.n), ref, lately, say };
  });
  const max = Math.max(1, ...list.flatMap((c) => [c.ref || 0, ...c.rows.map((r) => r.value || 0)])), per = max < 120 ? 1 : 60;
  for (const c of list) c.line = isNum(c.ref) ? [c.ref, `${c.lately ? '现在' : '平时'} ${spanMin(c.ref)}`] : null;
  const unit = per > 1 ? '小时' : '分钟', marks = valueTicks(max / per, 3).values.filter((v) => v * per <= max).map((v) => [v * per, num(v)]);
  return { list, max, n: sum(list, (c) => c.n), unit, marks, aside: [...marks.map((m) => `${m[1]} ${unit}`), ...list.map((c) => c.line ? c.line[1] : '')] };
}

const LONG = 336;                        // an hour of the day needs more than three days to be told from the others: two weeks

/** The records of the hours for requests of one size, {size, records}. Where these are too few to tell 24 hours apart it is one card again. */
function byTheHour(long, spot, f, size) {
  const places = computing(long), lanes = lanesOf(spot || long, f, size);
  if (size > 1) {
    const records = places.map((c) => ({ name: c.name, record: (c.wait_by_hour_of || {})[size] || [] }));
    if (records.some((c) => sum(c.record, (r) => r[2]) >= THIN * DAY)) return { size, records: records.map((c) => { const l = lanes.find((x) => x.name === c.name); return { ...c, now: l && isNum(waitOf(l.c).now) ? l.soon : null, usual: l ? l.wait.p50 : null }; }) };
  }
  return { size: 1, records: places.map((c) => ({ name: c.name, record: c.wait_by_hour, ...waitOf(((spot || long).clusters).find((x) => x.name === c.name)) })) };
}

function hours(spot, ahead, size) {
  // Where two weeks are not to be had the same three days have to do.
  const o = { id: 'hours', class: 's-hours', title: '几点交最快' }, long = use('/api/spot', { hours: LONG }, { every: 900, slot: 'spot.hours' }), a = long.error && !long.data ? spot : long, d = a.data;
  const wait = pending(a, 200), from = new Date(now() * 1000).getHours();
  if (wait) return panel(Object.assign(o, { picture: false }), wait);
  const m = memo('spot.day', [d, spot.data, ahead.data, size, from], () => { const { size: of, records } = byTheHour(d, spot.data, ahead.data, size); return { of, ...daysOf(records, from) }; }), { list } = m, days = num(d.hours / 24);
  if (!list.length) return panel(Object.assign(o, { picture: false }), empty(`近 ${days} 天没有新请求`));
  return panel(Object.assign(o, { title: m.of > 1 ? `几点交最快，${num(m.of)} 张的请求` : o.title, name: '每个钟点交要等多久', end: h('span', { class: 's-span' }, m.of === size ? `近 ${days} 天的 ${num(m.n)} 个${size > 1 ? '' : '请求'}` : `${num(size)} 张的请求太少，这里按 1 张的算`),
    table: () => ({ head: ['几点交', ...list.flatMap((c) => [{ text: c.name + ' 一半等几分钟以内', num: true }, { text: '请求数', num: true }])], rows: Array.from({ length: DAY }, (_, i) => [pad2((from + i) % DAY) + ':00', ...list.flatMap((c) => [c.rows[i].value, c.rows[i].n])]) }),
  }), memo('spot.hours', [m], () => h('div', { class: 's-beats' }, list.map((c, i) => h('div', { key: c.name, class: 's-beat' }, said(c.name, ...c.say),
    h('div', { class: 'fill' }, h(HoursChart, { label: `${c.name} 每个钟点交的请求要等多久：${c.say.join('，')}`, height: 'fill', max: m.max, marks: m.marks, unit: m.unit, aside: m.aside, axis: i === list.length - 1, rows: c.rows, ref: c.line, tip: (r) => hourTip(r, c) })))))));
}

function hourTip(r, { name, ref, lately }) {
  const box = el('div', { class: 'tip-in' }, tipHead(`${name}，${r.hour} 点到 ${r.hour + 1} 点交的请求`));
  if (r.n) box.appendChild(tipFigures([['一半等', isNum(r.value) ? spanMin(r.value) + '以内' : '大半还没开跑'], ['请求', num(r.n) + ' 个'], isNum(ref) && [lately ? '现在要等' : '平时等', spanMin(ref)]].filter(Boolean)));
  if (r.few) box.appendChild(el('div', { class: 'tip-foot' }, r.n ? '请求太少，先当参考' : '没有请求'));
  return box;
}
