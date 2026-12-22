/* Short messages in the corner that go away by themselves. */

import { h, classes } from '../core/dom.js';
import { invalidate } from '../core/app.js';
import { icon } from './icons.js';

let shown = [], next = 1;

function drop(id) {
  const t = shown.find((x) => x.id === id);
  if (!t || t.leaving) return;
  t.leaving = true;
  clearTimeout(t.timer);
  invalidate();
  setTimeout(() => { shown = shown.filter((x) => x.id !== id); invalidate(); }, 200);
}

/** toast('已复制', {kind: 'good'}); with `action: {text, run}` it stays longer and has a button. */
export function toast(text, o = {}) {
  const same = shown.find((t) => t.text === text && !t.leaving);
  const t = same || { id: next++, text };
  t.kind = o.kind || 'info';
  t.action = o.action || null;
  clearTimeout(t.timer);
  t.timer = setTimeout(() => drop(t.id), o.ms || (t.action ? 9000 : t.kind === 'critical' ? 8000 : 3200));
  if (!same) shown = shown.concat(t).slice(-3);
  invalidate();
  return () => drop(t.id);
}

export function toasts() {
  return h('div', { key: 'toasts', class: 'toasts', role: 'status', 'aria-live': 'polite' }, shown.map((t) =>
    h('div', { key: t.id, class: classes('toast', 'is-' + t.kind, t.leaving && 'is-leaving') },
      icon(t.kind, 'toast-icon'),
      h('span', { class: 'toast-text' }, t.text),
      t.action && h('button', { type: 'button', class: 'toast-action', onclick: () => { drop(t.id); t.action.run(); } }, t.action.text),
      h('button', { type: 'button', class: 'toast-close', 'aria-label': '关闭', onclick: () => drop(t.id) }, icon('close')))));
}
