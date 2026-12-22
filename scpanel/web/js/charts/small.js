/* Small graphics that stand beside a number or in a table row. */

import { classes, h } from '../core/dom.js';
import { clamp, isNum, num } from '../core/format.js';

const r1 = (v) => Math.round(v * 10) / 10;

/** The course of one value, w × ht pixels: an area with its line, null leaves a gap. */
export function spark(values, { w = 96, ht = 24, max, min = 0, color = 'var(--ink-2)', line = false, label } = {}) {
  const n = values.length, known = values.filter(isNum);
  if (n < 2 || !known.length) return h('svg', { class: 'spark', width: w, height: ht, viewBox: `0 0 ${w} ${ht}`, 'aria-hidden': 'true' });
  const top = max || Math.max(...known, min + 1), x = (i) => r1(i / (n - 1) * (w - 2) + 1), y = (v) => r1(ht - 1.5 - (clamp(v, min, top) - min) / (top - min) * (ht - 3.5));
  let d = '', area = '', from = null;
  values.forEach((v, i) => {
    if (!isNum(v)) { if (from !== null) area += `L${x(i - 1)} ${ht}L${x(from)} ${ht}Z`; from = null; return; }
    d += `${from === null ? 'M' : 'L'}${x(i)} ${y(v)}`;
    area += `${from === null ? 'M' : 'L'}${x(i)} ${y(v)}`;
    if (from === null) from = i;
  });
  if (from !== null) area += `L${x(n - 1)} ${ht}L${x(from)} ${ht}Z`;
  return h('svg', { class: 'spark', width: w, height: ht, viewBox: `0 0 ${w} ${ht}`, role: label ? 'img' : null, 'aria-label': label, 'aria-hidden': label ? null : 'true', style: { '--c': color } },
    line ? null : h('path', { class: 'spark-area', d: area }), h('path', { class: 'spark-line', d }));
}

/** A share of a whole, with an optional mark (a limit, the average of the others). */
export function meter(share, { mark, color, tone, label } = {}) {
  const v = clamp(share || 0, 0, 1);
  return h('span', { class: classes('meter', tone && 'is-' + tone), role: 'img', 'aria-label': label || num(v * 100) + '%', style: color ? { '--c': color } : null },
    h('i', { style: { width: (v * 100).toFixed(1) + '%' } }),
    isNum(mark) ? h('u', { style: { left: (clamp(mark, 0, 1) * 100).toFixed(1) + '%' } }) : null);
}
