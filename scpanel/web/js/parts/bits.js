/* The small pieces the pages are made of: figures, marks of state, project names, comparisons, legends, detail lists, and
 * what stands in the place of something that is not there yet. */

import { h, classes } from '../core/dom.js';
import { ago, isNum, num, phaseText } from '../core/format.js';
import { project } from '../core/names.js';
import { go } from '../core/router.js';
import { ACTIVE } from '../core/runs.js';
import { saidAbove } from '../core/status.js';
import { rampCss } from '../charts/core.js';
import { icon } from './icons.js';

/* --------------------------------------------------------------- figures */

/** A figure with its unit in a smaller size: figure('223', '卡时', 'l'). Sizes: s, m, l, xl. */
export function figure(value, unit, size = 'm', o = {}) {
  return h('span', { class: classes('fig', 'is-' + size, o.class) }, h('b', { class: 'num' }, value), unit ? h('small', null, unit) : null);
}

/**
 * A comparison with an earlier moment: "−11 近 1 小时". `good`: the direction that is welcome ('up', 'down' or null).
 * The arrow and the sign carry the direction, so the colour is never alone.
 */
export function delta(diff, { digits = 0, unit = '', after = '', good = null, hint } = {}) {
  if (!isNum(diff)) return null;
  const r = Math.round(diff * 10 ** digits) / 10 ** digits;
  const way = r > 0 ? 'up' : r < 0 ? 'down' : 'level';
  return h('span', { class: classes('delta', way !== 'level' && good && (way === good ? 'is-good' : 'is-bad')), title: hint },
    way === 'level' ? '持平' : [icon(way, 'delta-way'), num(Math.abs(r), digits) + unit], after ? h('span', { class: 'delta-after' }, after) : null);
}

/* ----------------------------------------------------------------- marks */

const PHASE_ICON = { running: 'running', queued: 'queued', starting: 'queued', recovering: 'running', stopping: 'running', succeeded: 'done', failed: 'failed', stopped: 'stopped', deleted: 'stopped', unknown: 'none' };

/** The state of a run as one word: reclaimed spot runs are a state of their own. */
export const stateOf = (j) => (j.reclaimed || j.maybe_preempted) && j.phase === 'failed' ? 'taken' : j.phase;
export const stateText = (j) => stateOf(j) === 'taken' ? '被收回' : phaseText(j.phase);
/** What that word rests on; for tooltips, and the sheet of the marks. */
export const TAKEN = '闲时任务开跑以后失败，平台不说原因，都先算被收回。程序自己报错退出的也在里面，任务详情里会说哪一种更像';
/** What card hours count for that are said to have been put to use. */
export const WORKED = '按利用率折算，真正在算的卡时。其余是没用上';
/** Where tasks come from, for pages that have none: the panel itself changes nothing. */
export const SUBMIT = '这个面板只看不改。任务在平台网页上交，或者用 sco 命令行交，交了以后这里就会出现';
/** And the one thing worth knowing before the first one. */
export const WHERE = { text: '现在交到哪个集群好', run: () => go('spot') };

/** The mark of a run's state. What holds cards or asks for some wears its project's colour, also while it recovers or stops. */
export function phase(j, o = {}) {
  const s = stateOf(j), color = ACTIVE.has(s) ? project(j.project).color : null;
  return h('span', { class: classes('phase', 'is-' + s), style: color ? { '--c': color } : null, title: o.text ? null : stateText(j) },
    icon(s === 'taken' ? 'taken' : PHASE_ICON[s] || 'none', null, o.text ? null : stateText(j)), o.text ? stateText(j) : null);
}

/** A swatch: solid for what runs, hollow for what waits. */
export const swatch = (color, hollow) => h('i', { class: classes('sw', hollow && 'is-hollow'), style: { '--c': color } });

/** A project's name with its colour. */
export function projectTag(id, o = {}) {
  const p = project(id);
  return h('span', { class: classes('ptag', o.class), title: p.name.length > 10 ? p.name : null }, swatch(p.color), h('span', { class: 'ptag-name' }, p.name));
}

export const LEVELS = { critical: '严重', warning: '注意', good: '好消息', info: '提示' };
export const levelIcon = (level) => icon(level in LEVELS ? level : level === 'error' ? 'critical' : level === 'warn' ? 'warning' : 'info', 'lv is-' + ({ error: 'critical', warn: 'warning' }[level] || level), LEVELS[level]);

/** "3 分钟前", kept up to date without drawing the page again. */
export const since = (t, after = '') => isNum(t) ? h('time', { 'data-ago': t, 'data-after': after, datetime: new Date(t * 1000).toISOString() }, ago(t) + after) : null;

/* --------------------------------------------------------------- legends */

/** legend([{id, name, color, shape, value}], {focus, onFocus}): the entries can be pointed at to single out their series. */
export function legend(items, o = {}) {
  return h('ul', { class: classes('legend', o.class) }, items.filter(Boolean).map((it) => {
    const inside = [h('i', { class: classes('key', 'is-' + (it.shape || 'area')), style: { '--c': it.color } }), h('span', null, longName(it.name)), it.value !== undefined ? h('b', null, it.value) : null];
    return h('li', { key: it.id || it.name, class: classes(o.focus && o.focus !== it.id && 'is-back') }, o.onFocus
      ? h('button', { type: 'button', onpointerenter: () => o.onFocus(it.id), onpointerleave: () => o.onFocus(null), onfocus: () => o.onFocus(it.id), onblur: () => o.onFocus(null), onclick: () => o.onPick && o.onPick(it.id) }, inside)
      : inside);
  }));
}

/** A name in a place that may be too short for it. The middle gives way: the end tells the runs of one series apart. */
export function longName(name) {
  const s = String(name ?? ''), at = Math.max(s.lastIndexOf('-'), s.lastIndexOf('_')), n = at > 0 && s.length - at <= 12 ? s.length - at : 6;
  return s.length < 12 ? s : h('long-name', { title: s }, h('name-head', null, s.slice(0, -n)), h('name-tail', null, s.slice(-n)));
}

/** The key of a ramp: what its two ends mean. */
export const rampKey = (lo, hi, prefix, last) => h('span', { class: 'ramp-key' }, lo, h('i', { style: { background: rampCss(prefix, last) } }), hi);

/* ------------------------------------------------------------- detail list */

/** Pairs of a name and a value: [[name, value], …]; pairs without a value are left out. */
export function facts(rows, o = {}) {
  return h('dl', { class: classes('facts', o.class) }, rows.filter((r) => r && r[1] !== null && r[1] !== undefined && r[1] !== '').map((r) =>
    h('div', { key: r[0] }, h('dt', null, r[0]), h('dd', { title: r[2] }, r[1]))));
}

/* ------------------------------------------------- nothing, not yet, not possible */

/** action: {text, run}, or a list of them. */
export function empty(text, o = {}) {
  return h('div', { class: classes('empty', o.class) }, o.icon ? icon(o.icon) : null, h('p', null, text), o.note ? h('small', null, o.note) : null,
    o.action ? h('div', { class: 'empty-acts' }, [].concat(o.action).map((a) => h('button', { key: a.text, type: 'button', class: 'btn', onclick: a.run }, a.text))) : null);
}

/** Bars where the content will be, of about its height. */
export const waiting = (height = 120) => h('div', { class: 'waiting-box', style: { height: height + 'px' }, role: 'status', 'aria-label': '正在读取' }, h('i'), h('i'), h('i'));

/**
 * What to show while an answer of use() is missing: nothing when it is there, bars while it loads, the reason when it
 * failed. `const w = pending(answer, 200); if (w) return w;`
 */
export function pending(answer, height, again) {
  if (answer.data !== undefined) return null;
  if (answer.error) return saidAbove(answer.error.message) ? empty('没有取到', { class: 'is-quiet' }) : empty('没有取到数据', { icon: 'warning', note: answer.error.message, action: again ? { text: '再试一次', run: again } : null });
  return waiting(height);
}
