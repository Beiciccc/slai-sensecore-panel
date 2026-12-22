/* What is said about one card or one request when it is pointed at. */

import { el, svgEl } from '../core/dom.js';
import { afterwards, isIdle, nthOf, STATES, stillFor } from '../core/cards.js';
import { state } from '../core/data.js';
import { ago, clock, gpuText, isNum, join, now, num, pct, quotaText, spanMin, spanSec, when } from '../core/format.js';
import { clusterShort, project } from '../core/names.js';
import { forecast, isLate, usualOf } from '../core/queue.js';
import { isSlice, keyOf } from '../core/runs.js';
import { whyUnread } from '../core/status.js';
import { ramp } from '../charts/core.js';
import { PAUSE, RING, START } from '../charts/tile.js';

/** The last hours of one card as small bars, a missing sample as a gap. rests: which of the values lie in a time without work. */
export function history(values, { w = 210, ht = 30, most = 48, rests = [] } = {}) {
  const per = Math.max(1, Math.ceil(values.length / most)), n = Math.ceil(values.length / per), color = ramp('--u', 4), bw = w / n;
  const svg = svgEl('svg', { class: 'history', width: w, height: ht, viewBox: `0 0 ${w} ${ht}`, 'aria-hidden': 'true' });
  // The ground over the whole span: the empty part of it is time in which the card did not run yet.
  svg.appendChild(svgEl('rect', { y: ht - 1, width: w, height: 1, fill: 'var(--line-2)' }));
  for (let i = 0; i < n; i++) {
    const a = Math.max(0, values.length - (n - i) * per), b = values.length - (n - 1 - i) * per, got = values.slice(a, b).filter(isNum), rest = values.slice(a, b).every((v, i) => !isNum(v) || rests[a + i]);
    if (!got.length) continue;
    const v = got.reduce((a, b) => a + b, 0) / got.length, h = Math.max(2, v / 100 * ht);
    svg.appendChild(svgEl('rect', { x: i * bw, y: ht - h, width: Math.max(1, bw - 1), height: h, rx: 1, fill: rest ? 'var(--warn)' : color(Math.max(0.1, v / 100)) }));
  }
  return svg;
}

/** The first line of a tooltip about a run: its name, and the name of its job at the right end. */
export const tipHead = (title, job, color, hollow) => el('div', { class: 'tip-title is-row' }, color ? el('i', { class: 'sw' + (hollow ? ' is-hollow' : ''), style: { '--c': color } }) : null, el('span', null, title), job ? el('code', null, job) : null);

/** Names over their values, next to each other: [name, value, a small line below it]. */
export const tipFigures = (rows) => el('dl', { class: 'tip-figs' }, rows.map(([name, value, more]) => el('div', null, el('dt', null, name), el('dd', null, value), more ? el('dd', { class: 'tip-more' }, more) : null)));

/** The memory of a card in GiB: how much is used, how much there is, and how much is left. */
export const roomOf = (c) => c.got && isNum(c.got.used) && isNum(c.got.total) ? { used: num(c.got.used), total: num(c.got.total), left: num(Math.max(0, c.got.total - c.got.used)) } : null;
/** How many programs use a card. One that stands still without any has lost its program; with one, that hangs. */
export const programs = (c) => !c.got || !isNum(c.got.procs) ? null : c.got.procs ? `${num(c.got.procs)} 个进程` : '没有进程';
/** What the tool said when it could not read a container, short enough for a line. */
export const inWords = (missed) => { const t = missed && missed.text && missed.text.trim().split('\n')[0]; return t ? t.length > 72 ? t.slice(0, 71) + '…' : t : null; };

function idleSign(state) {
  const svg = svgEl('svg', { class: state === 'new' ? 'ic' : 'ic warn', viewBox: '0 0 18 18', 'aria-hidden': 'true' });
  svg.appendChild(svgEl('path', { d: { stall: PAUSE, new: START }[state] || RING }));
  return svg;
}

/** Why a card has no figure: nothing is read here at all, its container could not be read, or the last reading is too old for the present. */
export function whyNone(c) {
  const g = state.snap.gpu || {};
  return g.reason ? g.reason_text || '没有显卡采样' : isNum(c.was) ? `读数旧了，${clock(c.read)} 时利用率 ${num(c.was)}%${c.missed ? `，后来没读到：${whyUnread(c.missed.kind)}` : ''}` : c.missed ? '没读到：' + whyUnread(c.missed.kind) : '还没采样';
}
/* A reading of the round before the last one, or an older one: how old it is. */
const aged = (c) => { const g = state.snap.gpu || {}; return isNum(c.read) && now() - c.read > 2.2 * (g.period_seconds || 300) + 60; };

export function cardTip(c) {
  const p = project(c.project), deg = (v) => isNum(v) ? num(v) + ' °C' : '—', watt = (v) => isNum(v) ? num(v) + ' W' : '—';
  const ran = isNum(c.started) ? (c.state === 'none' ? '跑了 ' : '已跑 ') + spanSec(now() - c.started) : '';
  const box = el('div', { class: 'tip-in' }, tipHead(c.title, c.job),
    el('div', { class: 'tip-note' }, [p.name, clusterShort(c.clusterName || c.cluster), quotaText(c.quota), ran, nthOf(c)].filter(Boolean).join(' · ')));
  if (c.state === 'none') { box.appendChild(el('div', { class: 'tip-foot' }, el('div', null, whyNone(c)), inWords(c.missed) ? el('div', null, inWords(c.missed)) : null)); return box; }
  const room = roomOf(c);
  box.appendChild(tipFigures([['利用率', pct(c.util, 0) + '%', programs(c)], ['显存', isNum(c.mem) ? pct(c.mem, 0) + '%' : '—', room && `${room.used} / ${room.total} GiB`], ['温度', deg(c.temp)], ['功率', watt(c.power), c.got && isNum(c.got.limit) ? `上限 ${num(c.got.limit)} W` : null]]));
  if (c.hist && c.hist.util.length) box.appendChild(history(c.hist.util, { w: 248, rests: c.rests }));
  if (isIdle(c)) box.appendChild(el('div', { class: 'tip-foot is-warn' }, idleSign(c.state), `${STATES[c.state]}，${stillFor(c)}没在算`));
  if (c.state === 'new') box.appendChild(el('div', { class: 'tip-foot' }, idleSign('new'), '刚开跑，还没开始算'));
  // One low reading is no idleness yet, and the notices do not call it that.
  if (c.state === 'ok' && isNum(c.util) && c.util < 5) box.appendChild(el('div', { class: 'tip-foot' }, '刚降下来，下次采样还是这样才算没在算'));
  if (c.missed) box.appendChild(el('div', { class: 'tip-foot' }, el('div', null, `刚才没读到（${whyUnread(c.missed.kind)}），上面是${isNum(c.read) ? ` ${ago(c.read)}的` : '再前一次的'}`), inWords(c.missed) ? el('div', null, inWords(c.missed)) : null));
  else if (aged(c)) box.appendChild(el('div', { class: 'tip-foot' }, `这是 ${ago(c.read)}读到的`));
  if (c.serving && c.serving !== c.project) box.appendChild(el('div', { class: 'tip-foot' }, join('现在在跑', project(c.serving).name, '的任务')));
  return box;
}

/** What is said about a card that was taken a short while ago, and what became of its run. */
export function lostTip(x) {
  const p = project(x.project), r = x.of, then = afterwards(r), f = then.run && !then.runs ? forecast().eta.get(keyOf(then.run)) : null, soon = f && isNum(f.p50) ? `，约 ${when(now() + f.p50 * 60)} 开跑` : '';
  return el('div', { class: 'tip-in' }, tipHead(x.title, r.name, p.color), el('div', { class: 'tip-note' }, [p.name, clusterShort(r.cluster_display || x.cluster), quotaText(r.quota)].join(' · ')),
    tipFigures([['被收回', clock(x.ended)], ['跑了', isNum(r.started) ? spanSec(x.ended - r.started) : '—']]), el('div', { class: 'tip-foot' }, then.text + soon));
}

/** f: its forecast {p20, p50, p80} in minutes from now, null when there is none, undefined where nobody asked for one. What is starting runs
 *  within moments; for some nobody can say when, mostly for those that have waited longer than nearly all others did. */
export function requestTip(q, f) {
  const p = project(q.project), r = q.of, starting = r.phase === 'starting', at = (m) => when(now() + m * 60) + ' 前', rows = [['已经等了', spanSec(now() - r.created)]];
  if (!starting && f && isNum(f.p50)) rows.push(['一半可能', at(f.p50)]);
  if (!starting && f && isNum(f.p80)) rows.push(['八成可能', at(f.p80)]);
  const foot = starting ? ['马上开跑'] : f === undefined || (f && isNum(f.p50)) || forecast().pending ? [] : ['什么时候开跑说不准', usual(r)].filter(Boolean);
  return el('div', { class: 'tip-in' }, tipHead(q.title, r.name, p.color, true),
    el('div', { class: 'tip-note' }, [p.name, clusterShort(r.cluster_display || q.cluster), isSlice(r) ? gpuText(r) : r.gpus > 0 ? `${num(r.gpus)} 张` : '不用卡', starting ? '启动中' : '在排队'].join(' · ')), tipFigures(rows),
    foot.length ? el('div', { class: 'tip-foot' }, foot.map((line) => el('div', null, line))) : null);
}

/* How long requests for as many cards wait there, in the words of the run panel, or nothing where too few are known. */
function usual(r) {
  const u = usualOf(r);
  return u ? `近 ${u.days} 天要 ${num(r.gpus)} 张的请求，八成等 ${spanMin(u.p80)}以内${isLate(r) ? '，它等得比这久' : ''}` : '';
}
