/* What opens over the page beside the thing that was clicked: menus, and panels with anything in them. One is open at a
 * time; a click elsewhere, Escape, scrolling the page or changing the window's size closes it. */

import { h, classes } from '../core/dom.js';
import { after, invalidate } from '../core/app.js';
import { icon } from './icons.js';

let open = null;          // {id, anchor, view, align, label, box, place}

const node = () => document.getElementById('pop');

function place() {
  const el = node();
  if (!open || !el) return;
  if (!open.anchor.isConnected) { closePop(); return; }
  const a = open.anchor.getBoundingClientRect(), w = el.offsetWidth, ht = el.offsetHeight, W = document.documentElement.clientWidth, H = window.innerHeight, gap = 6;
  let x = open.align === 'end' ? a.right - w : open.align === 'center' ? a.left + a.width / 2 - w / 2 : a.left;
  x = Math.max(8, Math.min(W - w - 8, x));
  const below = a.bottom + gap + ht <= H - 8 || a.top < H - a.bottom;
  const y = below ? Math.min(a.bottom + gap, Math.max(8, H - ht - 8)) : Math.max(8, a.top - gap - ht);
  el.style.left = Math.round(x) + 'px';
  el.style.top = Math.round(y) + 'px';
  el.dataset.side = below ? 'below' : 'above';
}

/**
 * Open (or, for the same id, close) a panel beside `anchor`, an element or its id. view() returns its content and is called again on every render.
 * o: {align: 'start'|'end'|'center', label, focus: true to move the focus into it, class}
 */
export function togglePop(id, anchor, view, o = {}) {
  if (open && open.id === id) { closePop(); return; }
  open = Object.assign({ id, anchor: typeof anchor === 'string' ? document.getElementById(anchor) : anchor, view }, o);
  invalidate();
  after(() => {
    place();
    if (o.focus === false) return;
    const el = node(), first = el && el.querySelector('[data-first], button:not([disabled]), a[href], input, select');
    if (first) first.focus({ preventScroll: true });
  });
}

export function closePop(back) {
  if (!open) return;
  const a = open.anchor;
  open = null;
  invalidate();
  if (back && a.isConnected) a.focus({ preventScroll: true });
}
export const popOpen = (id) => !!open && (id === undefined || open.id === id);

/** Drawn last, above the page. */
export function popLayer() {
  if (!open) return null;
  after(place);
  return h('div', { key: 'pop-' + open.id, id: 'pop', class: classes('pop', open.class), role: open.menu ? 'menu' : 'dialog', 'aria-label': open.label,
    onkeydown: open.menu ? menuKeys : null }, open.view());
}

/* ----------------------------------------------------------------- menus */

function menuKeys(e) {
  const items = [...e.currentTarget.querySelectorAll('[role^=menuitem]:not([disabled])')], i = items.indexOf(document.activeElement);
  const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: items.length - 1 }[e.key];
  if (to === undefined) return;
  e.preventDefault();
  items[(to + items.length) % items.length].focus();
}

/** items: [{text, note, icon, checked, danger, disabled, run}], 'line' for a rule, or {title} for a heading. */
export function openMenu(id, anchor, items, o = {}) {
  const list = () => (typeof items === 'function' ? items() : items).filter(Boolean);
  togglePop(id, anchor, () => h('div', { class: 'menu' }, list().map((it, i) => {
    if (it === 'line') return h('hr', { key: 'l' + i });
    if (it.title) return h('div', { key: 't' + i, class: 'menu-title' }, it.title);
    return h('button', { key: it.text, type: 'button', class: classes('menu-item', it.danger && 'is-danger'), disabled: it.disabled,
      role: it.checked === undefined ? 'menuitem' : 'menuitemradio', 'aria-checked': it.checked === undefined ? null : String(!!it.checked),
      onclick: () => { if (!it.stay) closePop(true); it.run(); } },
    h('span', { class: 'menu-mark' }, it.checked ? icon('tick') : it.icon ? icon(it.icon) : null),
    h('span', { class: 'menu-text' }, it.text), it.note ? h('span', { class: 'menu-note' }, it.note) : null);
  })), Object.assign({ menu: true }, o));
}

/** The three dots that open a menu. */
export function moreButton(id, items, o = {}) {
  return h('button', { type: 'button', 'data-nopicture': true, class: classes('more', o.class), 'aria-haspopup': 'menu', 'aria-expanded': String(popOpen(id)), 'aria-label': o.label || '更多', title: o.label || '更多',
    onclick: (e) => openMenu(id, e.currentTarget, items, { align: 'end', label: o.label }) }, icon(o.icon || 'more'));
}

export function startPops() {
  document.addEventListener('pointerdown', (e) => {
    if (!open) return;
    const el = node();
    if ((el && el.contains(e.target)) || open.anchor.contains(e.target)) return;
    closePop();
  }, true);
  // What it belongs to moves away with what scrolls; a log that goes on elsewhere is no reason.
  document.addEventListener('scroll', (e) => { if (open && e.target.contains(open.anchor)) closePop(); }, { passive: true, capture: true });
  window.addEventListener('resize', () => closePop());
}
