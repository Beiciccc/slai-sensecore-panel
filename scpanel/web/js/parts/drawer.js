/* One run, beside the page: how it stands and, when it was taken back, what points to the reason and what has become of its name; what
 * its cards do; how long it may stay, or when it may start and whether another cluster would be quicker; how the runs of its name ended; and its log. The run is the address argument
 * `job`, so that a link or Back leads to it.
 *
 * It does not block the page: another card or row can be clicked while it is open and takes its place. */

import { h, classes, el, memo } from '../core/dom.js';
import { isStorming, lanesOf, NEAR, SPAN, takes } from '../core/advice.js';
import { after, local } from '../core/app.js';
import { afterwards, average, cards, isIdle, lately, limits, nthOf, restsOf, restText, SIGNS, slices, STATES } from '../core/cards.js';
import { renew, state, use } from '../core/data.js';
import { keyed } from '../core/keys.js';
import { ago, clock, gpuText, isNum, join, midnight, monthDay, now, num, pctText, quotaText, spanLong, spanMin, spanParts, spanSec, stamp, stampFull, when, workerText } from '../core/format.js';
import { clusterShort, clusterWithin, project } from '../core/names.js';
import { forecast, isLate, usualOf } from '../core/queue.js';
import { whyUnread } from '../core/status.js';
import { go, hashFor, route, setArgs } from '../core/router.js';
import { endOf, isActive, isMine, isQueued, isRunning, isSlice, keyOf, rowsOf, runByKey, stopCommand, titleOf } from '../core/runs.js';
import { openWave, wavesOf } from '../core/waves.js';
import { BarChart } from '../charts/bars.js';
import { ramp, themeVersion, timeTicks, told } from '../charts/core.js';
import { endName, lifeOf, nameOf, outcomeOf } from '../charts/lanes.js';
import { Life, Pipes } from '../charts/lives.js';
import { Matrix } from '../charts/matrix.js';
import { empty, facts, figure, levelIcon, pending, phase, projectTag, stateOf, WHERE } from './bits.js';
import { programs, roomOf, tipFigures, tipHead } from './cards.js';
import { button, seg } from './controls.js';
import { chanceFigure, chanceOf, earlier, fate, FATE_NOTE, halfText, leftAt, livesOn, stayText, usualRun } from './fate.js';
import { icon } from './icons.js';
import { LogView } from './logview.js';
import { mood } from './mood.js';
import { MEASURES, packageOf, portion, reading, rug } from './package.js';
import { moreButton } from './pop.js';
import { copyText } from './share.js';

const HOUR = 3600, SPANS = [24, 72, 168, 336];     // the ranges of 任务, in hours

/* A moment in figures: the time, with its date when that is not the one of `to`, and the time from one to another or to the present. */
const moment = (t, to = now()) => monthDay(t) === monthDay(to) ? clock(t) : stamp(t);
const between = (a, b) => `${moment(a)} 到${b === null ? '现在' : ' ' + moment(b, a)}`;

const holds = (r) => r.gpus > 0 ? `${num(r.gpus)} 张` : isSlice(r) ? r.mig > 0 ? gpuText(r) : null : r.gpus === 0 ? '不用卡' : null;

/** What is said about a run when it is pointed at. `to`: the moment its data are from. `all`: {held, asked}, the cards of all runs of
 * its name at the moment pointed at, where they are too many to be seen one by one. */
export function runTip(r, to = now(), all = null) {
  const mine = isMine(r), p = project(r.project), end = r.ended ?? null, ran = isNum(r.started), at = (t) => moment(t, to), over = (end ?? to) - (ran ? r.started : r.created);
  return el('div', { class: 'tip-in' }, tipHead(titleOf(r), r.name, mine ? p.color : 'var(--px)', !ran),
    el('div', { class: 'tip-note' }, [mine ? p.name : r.user, clusterShort(r.cluster), holds(r)].filter(Boolean).join(' · ')),
    tipFigures(ran ? [['等了', spanSec(r.started - r.created)], ['开跑', at(r.started)], ['跑了', spanSec(over)], end === null ? ['结果', nameOf(r).replace('在跑', '还在跑')] : [at(end), nameOf(r)]]
      : [['提交', at(r.created)], [end === null ? '已经等了' : '等了', spanSec(over)], ...(end === null ? [] : [['没开跑就', endName(outcomeOf(r))]])]),
    all ? el('div', { class: 'tip-foot' }, `这时同名的在用 ${num(all.held)} 张${all.asked ? `，在排队 ${num(all.asked)} 张` : ''}`) : mine && ran && stateOf(r) === 'taken' && to - end < 24 * HOUR ? el('div', { class: 'tip-foot' }, afterwards(r).text) : null);
}

const st = local('drawer', { tab: 'about', at: null, card: null, show: 'util' });       // at: the run whose log was asked for
/* The step of the history that opened it, and the address it lies upon: closing goes back by that step, or every run that was looked at would leave a Back
 * that does nothing. When something was typed or chosen on the page meanwhile, the step stays and only the run is taken out of it. */
let opened = null;
const bare = () => hashFor(route.page, Object.assign({}, route.args, { job: null })), stepNow = () => (window.history.state || {}).step;
let back = null, handed = null;  // where the focus returns to, and the run as the page knew it

/** Open the details of a run (a job of the snapshot, a row of /api/runs, or a key). The focus returns to `from` later. */
export function openRun(run, from, tab) {
  const key = typeof run === 'string' ? run : keyOf(run), first = !route.args.job, under = bare();
  if (first) back = from || document.activeElement;
  handed = typeof run === 'string' ? null : { key, run };
  st.set({ tab: tab || st.tab, at: tab === 'log' ? key : null, card: null });
  setArgs({ job: key }, !first);
  if (first) opened = { step: stepNow(), under };
  after(() => { const d = document.getElementById('drawer'); if (d && !d.contains(document.activeElement) && keyed()) d.focus({ preventScroll: true }); });
}

/** The runs that were looked at, the last one first. */
export const looked = () => shelf;
let shelf = [];
const note = (run) => { if (!shelf.length || keyOf(shelf[0]) !== keyOf(run)) shelf = [run, ...shelf.filter((r) => keyOf(r) !== keyOf(run))].slice(0, 6); };

export function closeRun() {
  if (!route.args.job) return false;
  if (opened && opened.step === stepNow() && opened.under === bare()) window.history.back(); else setArgs({ job: null }, true);
  opened = null;
  if (back && back.isConnected && back.focus) back.focus({ preventScroll: true });
  back = null;
  return true;
}

export function drawer() {
  const key = route.args.job;
  if (!key) return null;
  // It is drawn outside of the pages: what goes wrong here must not take the whole window with it.
  try { return details(key); } catch (e) {
    console.error(e);
    return shell({ title: key.split(':')[0], body: empty('这个任务没有画出来', { icon: 'critical', note: String((e && e.message) || e) }) });
  }
}

/* The record of a run, or that there is none. It grows while the run goes on, is completed soon after the end, and hardly changes later. */
function recordOf(key, run) {
  const fresh = !!run && now() - (endOf(run) ?? Infinity) < HOUR / 6;
  return use('/api/job/history', { key }, { every: fresh ? 60 : 300, follow: !!run && isActive(run), slot: 'job:' + key });
}

function details(key) {
  // A notification names only the job. When it is long over the snapshot has it no more, but the record of the last weeks has.
  const known = runByKey(key), search = !known && !key.includes(':') ? use('/api/runs', { hours: 336 }, { every: 300, slot: 'drawer.named' }) : null, row = search && rowsOf(search.data).filter((r) => r.name === key).sort((a, b) => b.created - a.created)[0];
  const full = known ? keyOf(known) : row ? row.key : key;
  const past = full.includes(':') ? recordOf(full, known) : { data: undefined, error: null };
  const run = Object.assign({}, handed && handed.key === key ? handed.run : null, row, past.data ? past.data.job : null, known);
  if (!run.name || !state.snap) {
    const failed = past.error && past.error.status !== 404 ? past : search && search.error ? search : null, waits = !state.snap || past.pending || (search && search.pending && !search.error);
    return shell({ title: key.split(':')[0], body: failed ? pending(failed, 240, () => renew(failed === past ? '/api/job/history' : '/api/runs')) : waits ? pending(state.snap ? past.pending ? past : search : {}, 240) : empty('没有这个任务的记录', { icon: 'search' }) });
  }
  run.ended = endOf(run);
  run.reclaimed = stateOf(run) === 'taken';
  note(run);
  // The platform only hands out the log of a run that goes on. So the choice stays from one of them to the next, but an ended one opens with
  // its facts; and a log that is being read stays where it is when its run ends.
  const mine = isMine(run), logs = mine && isNum(run.started) && state.snap.config.logs_enabled !== false;
  if (logs && isRunning(run) && st.tab === 'log') st.at = key;
  const log = logs && st.tab === 'log' && st.at === key;
  return shell({ run, wide: log, title: titleOf(run),
    tools: [logs ? seg({ label: '看什么', value: log ? 'log' : 'about', options: [['about', '概况'], ['log', '日志']], onChange: (v) => st.set({ tab: v, at: key }) }) : null, menuOf(run, past, mine)],
    sub: [mine ? projectTag(run.project) : h('span', null, run.user), h('span', { title: run.cluster_display || run.cluster }, clusterShort(run.cluster)), h('span', null, [/^[A-Z]+$/.test(run.quota) && run.quota !== 'UNKNOWN' && quotaText(run.quota), holds(run)].filter(Boolean).join(' ')), copied(run.name, '任务号'),
      // Whoever stops this one stops the work of somebody else.
      isRunning(run) && run.serving && run.serving !== run.project ? h('span', { key: 'lent', class: 'lent' }, '在跑 ', projectTag(run.serving), ' 的任务') : null],
    body: log ? h(LogView, { key: 'log-' + run.name, name: run.name, started: run.started, over: isActive(run) ? null : run.ended, rest: restOf(run) }) : about(run, past, mine) });
}

function shell({ run, title, sub, tools, body, wide }) {
  return h('aside', { key: 'drawer', id: 'drawer', class: classes('drawer', wide && 'is-wide'), tabindex: '-1', 'aria-label': '任务详情：' + title },
    h('header', { class: 'drawer-head' }, h('div', { class: 'drawer-title' }, h('h2', null, title), tools,
      h('button', { type: 'button', class: 'icon-btn', 'aria-label': '关闭', title: '关闭（esc）', onclick: closeRun }, icon('close'))), sub ? h('div', { class: 'drawer-sub' }, sub) : null),
    h('div', { key: 'body' + (run ? keyOf(run) : ''), class: 'drawer-body', 'data-scroll': true }, body));
}

const copied = (text, what) => h('button', { key: text, type: 'button', class: 'copy', title: '复制' + what, onclick: () => copyText(text, '已复制' + what) }, h('span', { class: 'mono' }, text), icon('copy'));

function menuOf(run, past, mine) {
  const end = run.ended ?? now(), key = keyOf(run), first = Math.min(run.created, ...siblings(run, past).map((r) => r.created));
  // 任务 counts whole days from seven days on, and leaves out what had ended before.
  const begins = (n) => n < 168 ? now() - n * HOUR : midnight(now() - (n / 24 - 1) * 24 * HOUR), far = SPANS[SPANS.length - 1];
  return moreButton('run-more', [
    isMine(run) && now() - end < 168 * HOUR ? { text: '在时间线里看', icon: 'timeline', run: () => go('timeline', { from: Math.round(run.created - HOUR / 2), to: Math.round(Math.min(now(), end + HOUR / 2)), run: key }) } : null,
    end > begins(far) ? { text: '列出同名的', icon: 'jobs', run: () => go('jobs', { q: titleOf(run), view: 'runs', scope: isMine(run) ? null : 'all', user: isMine(run) ? null : run.user, hours: SPANS.find((n) => begins(n) < first) || far }) } : null,
    { text: '复制任务名', icon: 'copy', run: () => copyText(titleOf(run), '已复制任务名') },
    mine && isActive(run) ? { text: '停掉它：复制命令', icon: 'copy', run: () => copyStop(run) } : null].filter(Boolean), { label: '这个任务：更多' });
}
const copyStop = (run) => copyText(stopCommand(run.name), '已复制，粘到终端里执行');

/* ------------------------------------------------------------------ about */

function about(run, past, mine) {
  const to = state.snap.generated_at, life = lifeOf(run, to), read = mine ? readings(run, past) : null, due = mine && isQueued(run) ? expected(run) : null, lives = isNum(run.started) ? livesOn(run.cluster, run.quota) : null;
  const why = reasonOf(run, life, read), rest = resting(run, read);
  return [figures(run, life, read, due, lives, past, rest), sequel(run, why), rest ? remedies(run) : null, strip(run, life, due), mine && isQueued(run) ? elsewhere(run, past, due, to) : null, read ? gpus(run, past, read, to) : null, stays(run, life, lives), isQueued(run) ? queue(run, to) : null, history(run, past, to), happened(past), specs(run, mine)];
}

/* The card that does nothing, when that is all this run has; and for how many seconds. */
const resting = (run, read) => read && isRunning(run) && read.live.length && read.live.length === run.gpus && read.live.every(isIdle) ? read.live.reduce((a, b) => a.idleMin <= b.idleMin ? a : b) : null;
const restOf = (run) => { const c = resting(run, { live: cards().list.filter((x) => x.run === keyOf(run)) }); return c ? c.idleMin * 60 : null; };

/* One figure leads: how long it has been in the state it is in, or was until it ended. Where its cards do nothing, for how long is what counts. */
function figures(run, life, read, due, lives, past, rest) {
  const waits = life.ran === null, held = waits ? 0 : life.ran / HOUR * (run.gpus || 0), util = read && read.mean('util'), v = rest || !isRunning(run) ? null : chanceOf(lives, life.ran), [value, unit] = spanParts(rest ? rest.idleMin : (life.ran ?? life.waited) / 60), [about, some, unit6] = v === null ? [] : chanceFigure(v);
  const by = (min, word) => { const [day, time] = [null, ...when(due.at(min)).split(' ')].slice(-2); return [time, '前', day ? `${day}，${word}` : word]; };
  const more = waits ? due ? [by(due.p50, '一半可能开跑'), by(due.p80, '八成可能开跑')] : isQueued(run) && run.phase === 'queued' && forecast().data ? [['说不准', '', '什么时候开跑']] : [] : [
    rest && [...spanParts(life.ran / 60), '在跑'],
    read && (isNum(util) ? [num(util), '%', '平均利用率'] : past.pending && !past.data && ['—', '', '平均利用率']),
    v !== null && (lives.wave ? ['说不准', '', '6 小时内不被收回'] : [[h('i', null, about), some], unit6, '6 小时内不被收回']),
    !rest && [...spanParts(life.waited / 60), '等了'],
    (run.gpus > 1 || !isRunning(run)) && run.gpus > 0 && [held < 0.05 ? '<0.1' : num(held, held < 9.95 ? 1 : 0), '', '卡时']];
  const word = rest ? '没在算' : waits && run.ended !== null ? '没开跑就' + endName(life.state) : nameOf(run);
  return h('div', { key: 'figures', class: 'run-figs' }, h('div', { class: classes('run-lead', rest && 'is-warn') }, figure(rest && rest.longer ? '>' + value : value, unit), h('span', null, rest ? icon(SIGNS[rest.state]) : phase(run), word)),
    more.filter(Boolean).slice(0, 3).map(([n, u, name]) => h('div', { key: name }, figure(n, u), h('span', null, name))));
}

/* What there is to do about it. The panel itself stops nothing, it only gives the command. */
const remedies = (run) => h('div', { key: 'acts', class: 'run-acts' }, state.snap.config.logs_enabled === false ? null : button('看日志', () => st.set({ tab: 'log', at: keyOf(run) }), { icon: 'log' }), button('停掉它：复制命令', () => copyStop(run), { icon: 'copy', hint: stopCommand(run.name) }));

/* ---------------------------------------------- why it was taken, and what came after */

/* My runs around the end of this one. */
const around = (run) => now() - run.ended > 22 * HOUR ? use('/api/runs', { hours: 168 }, { every: 600, slot: 'drawer.runs' }).data : lately().data;

/* The platform does not say why. What happened around it and how it had run point to it: {text, wave, own: it rather ended by itself}. */
function reasonOf(run, life, read) {
  if (stateOf(run) === 'failed') return { text: '平台没给原因' + (!isMine(run) ? '' : life.ran === null ? '。先核对镜像、挂载和启动命令' : '，先看脚本写在 AFS 上的日志') };
  if (!run.reclaimed || life.ran === null) return null;
  const a = around(run), short = clusterShort(run.cluster), row = a && rowsOf(a).find((r) => keyOf(r) === keyOf(run)), near = run.near ?? (row ? row.near : null) ?? null;
  const wave = a && wavesOf(a.waves).find((w) => w.cluster === run.cluster && run.ended > w.t - 60 && run.ended < w.t_end + 60);
  if (wave) return { wave, text: `${when(wave.t)} 的回收潮里被收回，${short} 一共收回 ${num(wave.gpus)} 张` };
  if (near) return { text: `前后 5 分钟里${clusterWithin(run.cluster)}还收回了别人的 ${num(near)} 张卡` };
  const low = ((state.snap.gpu || {}).thresholds || {}).low_util_pct ?? 5, points = read ? read.course.flatMap((c) => c.points).filter((q) => isNum(q[1])) : [];
  const said = [life.ran < HOUR / 10 ? `开跑 ${spanSec(life.ran)}就断了` : points.length > 3 && points.every((q) => q[1] < low) ? '从头到尾没在算' : null, near === 0 ? `前后 5 分钟里${clusterWithin(run.cluster)}没有别的卡被收回` : null].filter(Boolean);
  return said.length ? { own: true, text: said.join('，') + '，可能是程序自己退出' } : { text: '平台不说原因，程序自己报错退出的也算在这里' };
}

/* The reason, and whether the name runs again: that is what one wants to know after a loss. Where it does not, nobody but its owner starts it. */
function sequel(run, why) {
  const lost = run.reclaimed || stateOf(run) === 'failed', a = lost && isNum(run.ended) && isMine(run) ? around(run) : null, then = a && afterwards(run, a), gone = then && then.kind === 'none' && run.reclaimed && now() - run.ended < 24 * HOUR;
  if (!why && !then) return null;
  const line = (key, sign, text, onclick) => h(onclick ? 'button' : 'p', { key, type: onclick ? 'button' : null, onclick }, sign, h('span', null, text), onclick ? icon('right', 'to') : null);
  return h('div', { key: 'sequel', class: 'run-sequel' }, why ? line('why', icon(why.wave ? 'flag' : 'info', why.wave ? 'crit' : ''), why.text, why.wave ? () => openWave(why.wave) : null) : null,
    then ? line('then', then.run ? phase(then.run) : icon('none'), then.text + (gone ? '。平台不会自己再交，要接着跑得再交一次' : ''), then.run ? (e) => openRun(then.run, e.currentTarget) : null) : null,
    gone ? h('div', { key: 'where', class: 'run-acts' }, button(WHERE.text, WHERE.run)) : null);
}

/* ---------------------------------------------------------- how long, and until when */

/* When it is likely to start: half of the similar requests, and eight in ten, had started by then. */
function expected(run) {
  const { eta, data: f } = forecast(), j = run.phase === 'starting' ? null : eta.get(keyOf(run));
  return j && isNum(j.p50) && isNum(j.p80) ? { p20: j.p20 ?? j.p50, p50: j.p50, p80: j.p80, at: (min) => (f.now || now()) + min * 60 } : null;
}

/* Its wait and its run as a strip, true to scale. */
function strip(run, life, due) {
  const { waited, ran, state: end } = life, note = ran === null ? isQueued(run) ? asks(run) : null : run.quota === 'RESERVED' && isRunning(run) ? h('p', { class: 'run-note' }, `标准${run.gpus > 0 ? '卡' : '资源'}，不会被提前收回`) : null;
  return h('section', { key: 'life' }, note, memo('drawer.life', [keyOf(run), waited, ran, end, due && due.p50], () => {
    const over = run.ended ?? null, moments = [{ at: ran === null ? 0 : -waited, text: when(run.created), word: '提交' }];
    if (ran !== null) moments.push({ at: 0, text: when(run.started), word: '开跑' });
    moments.push(over === null ? { at: ran ?? waited, text: '现在' } : { at: ran ?? waited, text: when(over), word: endName(end) });
    if (due) moments.push({ at: waited + due.p50 * 60, text: '约 ' + when(due.at(due.p50)), word: '开跑' });
    return h(Life, { key: keyOf(run), label: `等了 ${spanSec(waited)}${ran === null ? '' : `，跑了 ${spanSec(ran)}`}，${endName(end)}`, color: run.mine === false ? 'var(--px)' : project(run.project).color,
      gpus: run.gpus, end, waited, ran, ahead: due ? { p20: due.p20 * 60, p50: due.p50 * 60, p80: due.p80 * 60 } : null, moments,
      tip: (what) => what === 'ahead' ? { title: `${when(due.at(due.p20))} 到 ${when(due.at(due.p80))}`, at: due.at(due.p20), note: '六成可能在这段时间里开跑' }
        : what === 'wait' ? { title: `等了 ${spanLong(waited)}`, note: between(run.created, ran === null ? over : run.started) } : { title: `跑了 ${spanLong(ran)}`, note: between(run.started, over) } });
  }));
}

/* How long requests for as many cards wait there. */
function asks(run) {
  const u = usualOf(run);
  return u && h('p', { class: 'run-note' }, isLate(run) ? [h('b', null, '它等得比八成的请求都久'), '。'] : null, `近 ${u.days} 天要 ${num(run.gpus)} 张的，一半等 ${spanMin(u.p50)}以内，八成等 ${spanMin(u.p80)}以内`);
}

/* Whether to go on waiting or to hand it in again on another cluster. Both are reckoned as on 抢卡, for a job as long as the runs of this name usually
 * are: when it would be done on average, with the wait and the losses in it. Here a part of the wait may already be over. Where nobody can say when
 * it starts, the answer is the time until which staying is the better choice. */
const LENGTHS = [1, 2, 4, 6, 8, 12, 24], storm = (l) => isStorming(l) ? l.wait.p50 : 0;
function elsewhere(run, past, due, to) {
  const d = run.quota === 'SPOT' && run.phase === 'queued' && run.gpus > 0 ? use('/api/spot', { hours: 72 }, { every: 60 }).data : null, f = d && forecast().data;
  if (!f) return null;
  const lanes = memo('drawer.lanes', [d, f, run.gpus], () => lanesOf(d, f, run.gpus).filter((l) => l.course)), own = lanes.find((l) => l.name === run.cluster), ends = lanes.map((l) => (livesOn(l.name) || { end: 0 }).end);
  if (!own || lanes.length < 2 || Math.min(...ends) < 2 * HOUR) return null;
  const usual = usualRun(siblings(run, past), to), far = (n) => Math.abs(Math.log(n * HOUR / (usual ? usual.s : 6 * HOUR))), hours = LENGTHS.filter((n) => n * HOUR <= Math.min(...ends)).reduce((a, b) => far(b) < far(a) ? b : a), n = Math.min(SPAN, hours * 2);
  // Both begin with the wait of these hours: the one of this request, and for a new one what such a request has to expect there now.
  const move = (l, mode) => takes(l, n, mode) + storm(l), anew = (l, mode) => move(l, mode) + l.soon - l.wait.p50, stay = (mode) => move(own, mode) + (due ? due.p50 - own.wait.p50 : 0), other = lanes.filter((l) => l !== own).reduce((a, b) => anew(b, 'on') < anew(a, 'on') ? b : a);
  // 1: the other one is done sooner, -1: it is better to stay, 0: about the same.
  const better = (mode) => anew(other, mode) * NEAR < stay(mode) ? 1 : stay(mode) * NEAR < anew(other, mode) ? -1 : 0, over = better('over'), on = better('on'), there = join('重新交到', other.short), sooner = (/\w$/.test(there) ? ' ' : '') + '更早跑完。';
  // The minutes within which it has to start for staying to be the better choice; 0 where handing in is as good even if it started now.
  const [scratch, resumed] = ['over', 'on'].map((mode) => { const x = anew(other, mode) - move(own, mode) + own.wait.p50; return x >= (NEAR - 1) * anew(other, mode) ? x : 0; });
  const wait = (m) => m === Infinity ? [h('b', null, '留着等'), '，更早跑完'] : [`它 ${spanMin(m)}内开跑的话，`, h('b', null, '留着等'), '更早跑完'];
  const verdict = !due ? !scratch && !resumed ? [h('b', null, there), '，更早跑完'] : scratch && resumed ? wait(Math.min(scratch, resumed)) : [resumed ? '要从头再跑的活，' : '能续跑的活，', h('b', null, there), `${sooner}${resumed ? '能续跑的' : '要从头再跑的'}，`, wait(scratch || resumed)]
    : over + on === 2 || (over + on === 1 && over >= 0 && on >= 0) ? [h('b', null, there), '，更早跑完'] : over + on < 0 && over <= 0 && on <= 0 ? [h('b', null, '留着等'), '，更早跑完'] : !over && !on ? '留着等和换过去差不多'
    : on > 0 ? ['能续跑的活，', h('b', null, there), sooner + '要从头再跑的，留着等'] : ['要从头再跑的活，', h('b', null, there), sooner + '能续跑的，留着等'];
  const row = (l, word, wait) => h('tr', { key: l.name }, h('th', null, h('b', null, l.short), h('span', null, word), l.c.mood === 'normal' ? null : mood(l.c)), h('td', null, wait), h('td', null, pctText(leftAt(livesOn(l.name), hours * HOUR) * 100, 0)));
  return h('section', { key: 'where' }, h('div', { class: 'part-head' }, h('h3', null, '留着等，还是重新交'), h('span', { class: 'part-end' }, h('button', { type: 'button', onclick: () => go('spot', { hours, size: run.gpus, cluster: run.cluster }) }, '去抢卡比一比'))),
    h('p', Object.assign({ class: 'run-note' }, told(() => ({ title: '比的是平均多久跑完', note: '排队和被收回都算进去，和抢卡页的算法一样' }))), usual ? `它一般跑 ${spanSec(usual.s)}${usual.least ? '以上' : ''}。` : `按要跑 ${num(hours)} 小时算。`, verdict),
    h('table', { class: 'run-where' }, h('thead', null, h('tr', null, h('td', null), h('th', null, '一半可能开跑'), h('th', null, `开跑 ${num(hours)} 小时后没被收回`))),
      h('tbody', null, row(own, '留着等', due ? `${spanMin(due.p50)}内` : '说不准'), row(other, '重新交', `${spanMin(other.soon)}内`))));
}

/* How long the spot cards of its cluster are kept, and where this one stands among them. */
function stays(run, life, l) {
  if (!l || !isRunning(run)) return null;
  return h('section', { key: 'stays' }, h('div', { class: 'part-head' }, h('h3', null, '还能留多久'), l.wave ? h('span', { class: 'run-state' }, icon('wave', 'crit'), h('b', null, `${l.name} 正在回收`)) : null),
    h('p', Object.assign({ class: 'run-note' }, told(() => ({ title: halfText(l), note: FATE_NOTE(l, life.ran) }))), stayText(l, life.ran)),
    memo('drawer.fate', [l, life.ran], () => fate(l, { age: life.ran })));
}

/* ------------------------------------------------------------------ cards */

/* The cards of the run: {live: what the sampling says of them now, all: every card of mine, blind, error, course: their points while it ran,
 * mean(of): the average over its life}. */
function readings(run, past) {
  const { list: all, blind, error } = cards(), course = (past.data && past.data.cards) || null;
  return memo('drawer.read', [keyOf(run), all, blind, error, course], () => {
    const live = all.filter((c) => c.run === keyOf(run)), points = (course || []).flatMap((c) => c.points);
    return { live, all, blind, error, course: (course || []).filter((c) => c.points.length), mean: (of) => points.length ? average(points, (q) => q[MEASURES[of].at]) : null };
  });
}

/* A slice of a card: how hard it works nobody can read, what it has of the memory is known. */
function sliced(run) {
  const x = slices().find((y) => y.run === keyOf(run)), room = x && roomOf(x);
  if (!x || (!room && !x.missed)) return null;
  const more = [isNum(x.util) ? `利用率 ${num(x.util)}%` : null, isNum(x.temp) ? `${num(x.temp)} °C` : null, isNum(x.power) ? `${num(x.power)} W` : null, programs(x)].filter(Boolean).join('，');
  return h('section', { key: 'slices' }, h('div', { class: 'part-head' }, h('h3', null, gpuText(run)), h('span', { class: 'part-end' }, x.got ? `${ago(x.got.at)}读的` : null)),
    room ? h('p', { class: 'run-note' }, '显存用了 ', h('b', null, `${room.used} GiB`), `，还剩 ${room.left} GiB${more ? '。' + more : ''}`) : null,
    x.missed ? h('p', { class: 'run-note', title: x.missed.text }, `没读到：${whyUnread(x.missed.kind)}`) : null);
}

/* What a card has left besides its utilization, and when that was read. */
function rest(c) {
  const room = roomOf(c), n = programs(c);
  return !c.got ? null : h('p', { class: 'run-note', title: stampFull(c.got.at) }, room ? `显存用了 ${room.used} GiB，还剩 ${room.left} GiB。` : null, n ? [isIdle(c) && c.got.procs === 0 ? h('b', null, '没有进程了，程序已经退出') : n, '，'] : null, `${ago(c.got.at)}读的`,
    c.missed ? [`，刚才没读到：`, h('span', { title: c.missed.text }, whyUnread(c.missed.kind))] : null);
}

function gpus(run, past, read, to) {
  if (!(run.gpus > 0) && run.mig > 0) return sliced(run);
  if (!run.gpus || !isNum(run.started) || (!read.live.length && !past.pending && !read.course.length)) return null;
  const { live, blind } = read, low = live.filter(isIdle), one = live.find((c) => c.key === st.card) || low[0] || live[0], many = run.gpus > 1;
  return h('section', { key: 'cards' }, h('div', { class: 'part-head' }, h('h3', null, !many ? '显卡' : one ? nthOf(one) : `${num(run.gpus)} 张卡`), one && !blind ? doing(one) : null,
    h('span', { class: 'part-end' }, many && low.length && low.length < run.gpus ? `${num(low.length)} 张没在算` : one ? null : usually(read))),
  one ? closely(one, read) : null, one && !blind ? rest(one) : null,
  past.pending && !past.data ? pending(past, 120) : read.course.length ? [h('h4', { key: 'name' }, h('span', null, `${MEASURES[st.show].name}，${stretch(run, read.course)}`, st.show === 'util' && run.ended !== null ? heldStill(run, read.course) : null), holes(run, read.course, to) ? h('span', { class: 'run-gap' }, h('i'), '没读到') : null), memo('drawer.course', [read, to, st.show, one && one.key, themeVersion()], () => many ? rowsOver(run, read, one) : course(run, read.course[0].points, to))] : null);
}

/* What a card does now, and for how long when it holds still. */
const doing = (c) => {
  const lim = limits(state.snap), once = c.state === 'ok' && isNum(c.util) && c.util < lim.low_util_pct;
  return h('p', { class: classes('run-state', isIdle(c) && 'is-warn') }, icon(SIGNS[c.state]), h('b', null, once ? `这次读到 ${num(c.util)}%` : STATES[c.state]), once ? `连着 ${num(lim.idle_streak)} 次才算没在算` : isIdle(c) ? restText(c) : c.state === 'new' ? '还没开始算' : null);
};
/* What it was like on average, for a run that is over: the measures that the course below does not show. Pressing one of them draws that. */
const usually = (read) => Object.keys(MEASURES).filter((k) => k !== st.show && isNum(read.mean(k))).map((k, i) => {
  const { name } = MEASURES[k], said = `${name} ${reading(k, read.mean(k))}`;
  return h('button', { key: i, type: 'button', 'aria-label': `平均${said}，改画${name}`, onclick: () => st.set({ show: k }) }, i ? said : '平均' + said);
});

/* The package, and beside it the three measures that the course below does not show. Pressing one of them draws that. */
function closely(c, { all, blind, error }) {
  const why = (state.snap.gpu || {}).reason_text || (error ? '现在的读数读不出来' : '还没有读数');
  return h('div', { class: 'run-card' }, packageOf(c, blind), blind ? h('p', { class: 'run-note' }, why) : h('div', { class: 'rugs' }, Object.keys(MEASURES).filter((k) => k !== st.show).map((k) => rug(k, c, all, () => st.set({ show: k })))));
}

/* The part of its life the points are from: the sampling can have begun later than the run. */
function stretch(run, course) {
  const first = Math.min(...course.map((c) => c.points[0][0]));
  return `从${first - run.started < HOUR / 2 ? '开跑' : ` ${moment(first)} `}到${run.ended === null ? '现在' : '结束'}`;
}

/* Whether none of its cards was computing any more when it ended, and since when: often it was over long before it was taken away. Silent
 * when that is less than a quarter of an hour, and when the readings stop too long before the end to say it. */
function heldStill(run, course) {
  const low = ((state.snap.gpu || {}).thresholds || {}).low_util_pct ?? 5, each = (fn) => course.forEach((c) => c.points.forEach((q) => isNum(q[1]) && fn(q[0], q[1])));
  let worked = -Infinity, since = Infinity, until = -Infinity;
  each((t, util) => { if (util >= low) worked = Math.max(worked, t); });
  each((t) => { if (t > worked) { since = Math.min(since, t); until = Math.max(until, t); } });
  const rest = run.ended - since;
  return rest < HOUR / 4 || run.ended - until > rest / 3 ? null : ['，', h('b', null, worked < 0 ? '一直没在算' : `最后 ${spanSec(rest)}没在算`)];
}

/* Equal steps over the points of one card: [{t, q: [_, util, mem, temp, power] or null}]. */
function steps(points, t0, t1, most) {
  const wide = Math.max(300, (t1 - t0) / most), n = Math.max(1, Math.ceil((t1 - t0) / wide)), out = Array.from({ length: n }, (_, i) => ({ t: t0 + i * wide, list: [] }));
  for (const q of points) { const i = Math.floor((q[0] - t0) / wide); if (i >= 0 && i <= n) out[Math.min(i, n - 1)].list.push(q); }
  return { wide, steps: out.map(({ t, list }) => ({ t, q: list.length ? [t, 1, 2, 3, 4].map((v, k) => k ? average(list, (q) => q[k]) : v) : null })) };
}
/* Whether there are times in it for which nothing was read. */
const holes = (run, course, to) => course.some(({ points }) => points.length > 3 && steps(points, Math.max(run.started ?? points[0][0], points[0][0] - 600), run.ended ?? to, 70).steps.some((s) => s.q === null));
const span = (t, wide, far) => `${far ? stamp(t) : clock(t)} 到 ${clock(t + wide)}`, isFar = (a, b) => monthDay(a) !== monthDay(b);
/* All that was measured in a step, for its tooltip. */
const measured = (q) => Object.keys(MEASURES).filter((k) => isNum(q[MEASURES[k].at])).map((k) => ({ name: MEASURES[k].name, value: reading(k, q[MEASURES[k].at]) }));

function course(run, points, to) {
  const m = MEASURES[st.show], t0 = Math.max(run.started ?? points[0][0], points[0][0] - 600), t1 = run.ended ?? to, color = ramp(...m.ramp), marks = timeTicks(t0, t1, 400, 60);
  if (points.length < 4) return h('p', { class: 'run-note' }, t1 - (run.started ?? t0) < HOUR / 2 ? `${run.ended === null ? '才' : '只'}跑了 ${spanSec(t1 - run.started)}，只采样了 ${num(points.length)} 次` : `只采样了 ${num(points.length)} 次`);
  const items = (most) => { const { wide, steps: list } = steps(points, t0, t1, most), rests = restsOf(list.map(({ q }) => q && q[1]), t0, wide, run.started, cards().step);
    return list.map(({ t, q }, i) => ({ key: t, at: t, to: t + wide, title: span(t, wide, isFar(t0, t1)), missing: q === null, note: q === null ? '没读到' : measured(q).filter((x) => x.name !== m.name).map((x) => `${x.name} ${x.value}`).join(' · '),
      parts: q === null || !isNum(q[m.at]) ? [] : [{ id: st.show, name: m.name, color: st.show === 'util' && rests[i] ? 'var(--warn)' : color(Math.max(0.08, portion(st.show, q[m.at]))), value: q[m.at], least: 2 }] })); };
  return h(BarChart, { label: `这张卡从开跑起的${m.name}`, height: 104, items, pitch: 6, ticks: [0, m.hi / 2, m.hi], total: null, now: run.ended === null, format: (v) => reading(st.show, v), axis: (v) => v === m.hi && m.unit === '%' ? '100%' : num(v),
    tick: (it) => { const k = marks.find((x) => x.t >= it.key && x.t < it.to); return k ? k.text : null; } });
}

/* Several cards: one row each over the time of the run. */
function rowsOver(run, read, one) {
  const m = MEASURES[st.show], all = read.course.flatMap((c) => c.points.map((q) => q[0])), t0 = Math.min(...all), t1 = Math.max(...all) + 1, got = read.course.map((c) => steps(c.points, t0, t1, 90)), { wide, steps: { length: n } } = got[0];
  const keyAt = (c) => { const x = read.live.find((y) => y.worker === c.worker && y.gpu === c.gpu); return x ? x.key : c.worker + '#' + c.gpu; };
  const rows = read.course.map((c, i) => ({ key: keyAt(c), values: got[i].steps.map((s) => s.q && isNum(s.q[m.at]) ? portion(st.show, s.q[m.at]) : null), rests: st.show === 'util' ? restsOf(got[i].steps.map((s) => s.q && s.q[1]), t0, wide, run.started, cards().step) : null, text: reading(st.show, (read.live.find((x) => x.key === keyAt(c)) || {})[st.show] ?? null).replace('—', '') }));
  return h(Matrix, { label: `每张卡一行的${m.name}`, rows, t0, step: wide, n, now: run.ended === null, ramp: m.ramp, selected: one && one.key, onPick: one && ((key) => st.set({ card: key })),
    tip: (key, i) => { const k = rows.findIndex((r) => r.key === key), q = got[k].steps[i].q; return { title: `第 ${k + 1} 张，${span(t0 + i * wide, wide, isFar(t0, t1))}`, at: t0 + i * wide, note: q === null ? '没读到' : null, rows: q === null ? [] : measured(q) }; } });
}

/* ------------------------------------------------------------- the queue it is in */

/* Every request that is known to wait for spot cards of its cluster, the oldest first, as high as it has waited long. */
function queue(run, to) {
  const s = state.snap, key = keyOf(run), place = s.clusters.find((c) => c.name === run.cluster), total = place && place.by_quota && place.by_quota.SPOT ? place.by_quota.SPOT.queued_jobs : 0;
  const list = memo('drawer.queue', [s, key], () => run.quota !== 'SPOT' ? [] : s.jobs.filter((j) => j.cluster === run.cluster && j.quota === 'SPOT' && isQueued(j)).sort((a, b) => a.created - b.created));
  if (list.length < 2) return null;
  const n = list.findIndex((j) => keyOf(j) === key), whose = list.length < total ? '我的请求里' : '', older = n ? join(whose, `${num(n)} 个比它早`).slice(whose.length) : '排在最前面', groups = memo('drawer.waits', [list, to], () => [{ key: 'all', color: 'var(--px)', half: null,
    bars: list.map((j) => ({ key: keyOf(j), s: Math.max(0, to - j.created), end: 'queued', of: j, color: j.mine ? project(j.project).color : null })) }]);
  return h('section', { key: 'queue', class: 'run-past' }, h('div', { class: 'part-head' }, h('h3', null, '队伍'),
    h('span', { class: 'part-end' }, `${whose}${older}，${clusterShort(run.cluster)} 一共 ${num(Math.max(total, list.length))} 个`)),
  h(Pipes, { label: `在排队的 ${num(list.length)} 个请求各等了多久，${whose}${older}`, height: 'fill', timed: true, groups, selected: key, tip: (b) => runTip(b.of, to), onPick: (b, from) => openRun(b.of, from) }));
}

/* --------------------------------------------------------- the runs of its name */

/* As the history has them; without it the runs of today, or those the snapshot still knows. */
function siblings(run, past) {
  if (past.data) return rowsOf(past.data.siblings);
  if (past.pending) return [];
  const day = run.mine === false ? null : lately().data, s = state.snap, same = (r) => titleOf(r) === titleOf(run) && (r.user || run.user) === run.user;
  return memo('drawer.same', [day, s, titleOf(run), run.user], () => day ? rowsOf(day).filter(same) : [...(s.jobs || []), ...(s.recent || [])].filter(same).map((r) => Object.assign({}, r, { ended: endOf(r), reclaimed: stateOf(r) === 'taken' })));
}

function history(run, past, to) {
  const got = earlier(run, siblings(run, past), { slot: 'drawer', to, color: run.mine === false ? 'var(--px)' : project(run.project).color, tip: (r) => runTip(r, to), open: (r, from) => openRun(r, from) });
  return got && h('section', { key: 'past' }, h('div', { class: 'part-head' }, h('h3', null, '同名的任务'), h('span', { class: 'part-end' }, got.head)), got.rows);
}

/* ------------------------------------------------------------ events, details */

/* When it started and how it ended stands above already. */
const PLAIN = new Set(['job_running', 'job_finished', 'job_failed', 'job_stopped']);
function happened(past) {
  const list = ((past.data && past.data.events) || []).filter((e) => !PLAIN.has(e.kind));
  return list.length ? h('section', { key: 'events' }, h('div', { class: 'part-head' }, h('h3', null, '事件')), h('ul', { class: 'run-events' }, list.map((e) => h('li', { key: e.id }, levelIcon(e.level), h('span', null, e.title), h('span', { class: 'dim' }, when(e.t)))))) : null;
}

/* The word of the platform for the state, where it says more than ours: several of its states are one to us. */
const PLAINLY = { queued: 'QUEUEING', running: 'RUNNING', succeeded: 'SUCCEEDED', failed: 'FAILED', stopped: 'SUSPENDED' };
const stated = (run) => run.phase === 'deleted' ? '已在平台上删除' : run.state && run.state !== PLAINLY[run.phase] ? `${nameOf(run)}，平台写的是 ${run.state}` : null;

function specs(run, mine) {
  const size = [run.gpus > 0 || run.mig > 0 ? gpuText(run) : null, run.cpu ? num(run.cpu) + ' 核' : null, run.mem_gib ? num(run.mem_gib) + ' GiB 内存' : null].filter(Boolean).join(' · '), kinds = (((state.snap.gpu || {}).summary || {}).models || []).map((x) => x.name);
  return h('section', { key: 'facts' }, h('div', { class: 'part-head' }, h('h3', null, '明细')), facts([
    ['状态', stated(run)],
    ['规格', size || run.spec_desc], ['显卡型号', run.gpus > 0 ? mine && kinds.length === 1 ? kinds[0] : size ? run.spec_desc : null : null], ['规格编号', run.spec ? copied(run.spec, '规格编号') : null], ['镜像', run.image ? copied(run.image, '镜像') : null], ['集群', run.cluster ? copied(run.cluster, '集群名') : null],
    ['提交', stampFull(run.created)], ['开跑', isNum(run.started) ? stampFull(run.started) : null], ['结束', isNum(run.ended) ? stampFull(run.ended) : null], ['优先级', run.priority && run.priority !== 'NORMAL' ? run.priority : null],
    ['副本', run.nodes > 1 || (isRunning(run) && run.ready < run.nodes) ? `${num(run.nodes)} 个${isActive(run) ? `，${num(run.ready)} 个就绪` : ''}` : null], ['节点', isActive(run) && run.phase !== 'queued' ? workers(run) : null]]));
}

const moving = new Set();                // the runs whose containers are not all at work yet
/* The containers of a run, as the platform names them. It is asked when the panel opens, which takes a few seconds. */
function workers(run) {
  const dim = (text) => h('span', { class: 'dim' }, text);
  if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(run.name)) return dim('这个任务号查不了');
  const { data: a, error } = use('/api/job', { name: run.name }, { every: moving.has(run.name) ? 30 : 0, slot: 'worker:' + run.name }), list = (a && a.workers) || [], again = (text) => [dim(text + ' '), h('button', { type: 'button', class: 'link', onclick: () => renew('/api/job?name=' + run.name) }, '再试一次')];
  // Until every container is at work the platform is asked again.
  if (a && (!list.length || list.some((x) => !/^running$/i.test(x.phase || '')))) moving.add(run.name); else if (a) moving.delete(run.name);
  if (error) return again(error.status === 404 ? '平台上已经没有这个任务，可能被删了' : '没有取到：' + error.message);
  if (!a) return dim('正在问平台');
  if (!list.length) return a.workers_error ? again('没有取到：' + a.workers_error) : again('还没有容器');
  return h('ul', { class: 'workers' }, list.map((x) => h('li', { key: x.name }, copied(x.name, '节点名'), dim([workerText(x.phase), x.host_ip && '主机 ' + x.host_ip, x.pod_ip && '容器 ' + x.pod_ip].filter(Boolean).join(' · ')))));
}
