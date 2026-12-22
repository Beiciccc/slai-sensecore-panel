/* One card closely: the package it is built as, and where it stands among all of mine.
 *
 * MEASURES                      what is measured on a card: {name, unit, lo, hi, at: its place in a point of the history, ramp}
 * reading(id, value)            the value with its unit, or a dash
 * packageOf(card, blind, nth)   the die in the colour of its work between the memory stacks; `blind`: nothing can be measured
 *                               here, so it says how long the card has run; `nth`: which card of its job it is, written into the
 *                               sixth place, which carries no memory
 * rug(id, card, list, onclick)  a stroke for every card of the list that was read, the long one is this card; pointed at it says which place that is
 */

import { h, classes } from '../core/dom.js';
import { isIdle, shadeOfAge } from '../core/cards.js';
import { clamp, DASH, isNum, median, num, spanMin } from '../core/format.js';
import { hideTip, ramp, showTip } from '../charts/core.js';
import { PAUSE, RING, START } from '../charts/tile.js';
import { inkOn } from '../charts/wall.js';

/* Rose is the colour of work, so only the utilization has it. */
export const MEASURES = {
  util: { name: '利用率', unit: '%', lo: 0, hi: 100, at: 1, ramp: ['--u', 4] },
  mem: { name: '显存', unit: '%', lo: 0, hi: 100, at: 2, ramp: ['--m', 4] },
  temp: { name: '温度', unit: ' °C', lo: 20, hi: 90, at: 3, ramp: ['--m', 4] },
  power: { name: '功率', unit: ' W', lo: 0, hi: 700, at: 4, ramp: ['--m', 4] },
};
export const reading = (id, v) => isNum(v) ? num(v) + MEASURES[id].unit : DASH;
export const portion = (id, v) => clamp((v - MEASURES[id].lo) / (MEASURES[id].hi - MEASURES[id].lo), 0, 1);

/* Its place among the others, and what is usual for them. */
function standing(id, v, all) {
  const place = all.filter((y) => y > v).length + 1, same = all.filter((y) => y === v).length > 1;
  return { title: `${MEASURES[id].name} ${reading(id, v)}`, note: !isNum(v) || all.length < 2 ? null : `我的 ${num(all.length)} 张里${same ? '并列' : ''}第 ${num(place)} 高`,
    rows: all.length < 2 ? [] : [['最高', Math.max(...all)], ['一半高于', median(all)], ['最低', Math.min(...all)]].map(([name, y]) => ({ name, value: reading(id, y) })) };
}

const LEVELS = 9;                      // bricks in a stack of memory

/* The sixth place of an H100 carries no memory. */
function stack(i, share) {
  const x = i < 3 ? 12 : 220, y = 11 + i % 3 * 41, dummy = i === 5;
  return h('g', { key: i, class: classes('stack', dummy && 'is-dummy') }, h('rect', { class: 'well', x, y, width: 40, height: 36 }),
    dummy || share === null ? null : Array.from({ length: LEVELS }, (_, k) => h('rect', { key: k, class: k < Math.round(share * LEVELS) ? 'on' : 'off', x: x + 2, y: y + 34 - (k + 1) * 3.56, width: 36, height: 2.6 })));
}

export function packageOf(x, blind, nth) {
  const idle = !blind && (isIdle(x) || x.state === 'new'), age = isNum(x.age) ? spanMin(x.age * 60) : DASH, value = blind ? age : reading('util', x.util), word = blind ? '已跑' : '利用率';
  const fill = blind ? ramp('--m', 4)(shadeOfAge(x.age)) : x.util === null || idle ? null : ramp('--u', 4)(x.util / 100), style = { fill: fill ? inkOn(fill) : 'var(--ink)' };
  return h('svg', { class: 'package', viewBox: '0 0 272 142', overflow: 'visible', role: 'img', 'aria-label': `${nth ? `第 ${nth} 张，` : ''}${word} ${value}${blind ? '' : `，显存 ${reading('mem', x.mem)}`}` },
    h('rect', { class: 'board', x: 0.5, y: 0.5, width: 271, height: 141, rx: 3 }), h('path', { class: 'corner', d: 'M4 12V4h8' }),
    Array.from({ length: 6 }, (_, i) => stack(i, blind ? null : isNum(x.mem) ? x.mem / 100 : 0)),
    nth ? h('text', { class: 'nth', x: 240, y: 111, 'text-anchor': 'middle', 'dominant-baseline': 'central' }, String(nth)) : null,
    h('rect', { class: 'gpu', x: 63, y: 11, width: 146, height: 118, style: { fill: fill || 'var(--well)' } }),
    idle ? h('path', { class: classes('halt', x.state === 'new' && 'is-new'), d: { stall: PAUSE, new: START }[x.state] || RING, transform: 'translate(112.6 18.6) scale(2.6)', style: { 'stroke-width': 1.7 } }) : null,
    h('text', { class: 'big', x: 136, y: idle ? 92 : 70, 'text-anchor': 'middle', style }, value), h('text', { class: 'word', x: 136, y: idle ? 113 : 92, 'text-anchor': 'middle', style }, word));
}

export function rug(id, x, list, onclick) {
  const now = (y) => y.state === 'none' ? null : y[id], v = now(x), read = list.filter((y) => isNum(now(y))), at = (y) => 3 + portion(id, y) * 994;
  return h('button', { key: id, type: 'button', class: 'rug', 'aria-label': `${MEASURES[id].name} ${reading(id, v)}，改画${MEASURES[id].name}`, onclick,
    onpointermove: (e) => showTip(e.currentTarget, e.clientX, e.clientY, standing(id, v, read.map(now))), onpointerleave: (e) => hideTip(e.currentTarget) }, h('span', null, MEASURES[id].name), h('b', { class: 'num' }, isNum(v) ? [num(v), h('i', null, MEASURES[id].unit.trim())] : DASH),
    h('svg', { viewBox: '0 0 1000 16', preserveAspectRatio: 'none', 'aria-hidden': 'true' }, read.map((y) => h('line', { key: y.key, x1: at(y[id]), x2: at(y[id]), y1: 4.5, y2: 11.5 })),
      isNum(v) ? h('line', { key: 'me', class: 'me', x1: at(v), x2: at(v), y1: 1, y2: 15 }) : null));
}
