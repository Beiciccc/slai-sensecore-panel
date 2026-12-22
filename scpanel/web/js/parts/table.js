/* The table all long lists use: sorting by any column, a header that stays, keyboard movement, and only the rows near the
 * window in the document, so that ten thousand rows scroll like ten.
 *
 * table({name, columns, rows, key, sort, onRow, ...}) returns the tree. A column is
 *   {key, label, num, width, min, sort(row), first: 'asc'|'desc', cell(row), hint, tip, hide}
 *   hint: a sentence about what the column means, tip: more than that, as the content of a tooltip.
 *   width: a CSS width; one column without a width takes the rest.  hide: 'lg' | 'md' | 'sm', the size below which the
 *   column is left out (see parts.css).
 */

import { h, classes } from '../core/dom.js';
import { after, invalidate, local } from '../core/app.js';
import { DASH } from '../core/format.js';
import { rem } from '../core/size.js';
import { told } from '../charts/core.js';

const compare = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' }).compare;
const missing = (v) => v === null || v === undefined || v === '';

export function sortRows(rows, column, dir) {
  if (!column) return rows;
  const get = column.sort || ((r) => r[column.key]);
  const k = dir === 'asc' ? 1 : -1;
  // The values are read once each; rows without one come last either way, and equal ones keep their order.
  return rows.map((r, i) => [get(r), i, r]).sort((a, b) => {
    const x = missing(a[0]), y = missing(b[0]);
    if (x || y) return x && y ? a[1] - b[1] : x ? 1 : -1;
    const d = typeof a[0] === 'string' || typeof b[0] === 'string' ? compare(String(a[0]), String(b[0])) : a[0] - b[0];
    return d ? d * k : a[1] - b[1];
  }).map((x) => x[2]);
}

const WINDOW = 80;          // more rows than this and only the ones near the window are drawn
const ROOM = 12;            // rows drawn above and below what is visible

/* The part of a long table that is on screen, from the scroll position of the page. */
function span(st, count, rowHeight) {
  const box = st.body && st.body.isConnected ? st.body.getBoundingClientRect() : null;
  if (!box) return [0, Math.min(count, 60)];
  const from = Math.floor(-box.top / rowHeight) - ROOM;
  const to = Math.ceil((window.innerHeight - box.top) / rowHeight) + ROOM;
  // In steps of four rows, so that not every pixel of scrolling draws.
  const a = Math.max(0, Math.min(count, Math.floor(from / 4) * 4));
  return [a, Math.max(a, Math.min(count, Math.ceil(to / 4) * 4))];
}

const live = new Set();
function onScroll() {
  for (const st of live) {
    if (!st.body || !st.body.isConnected) { live.delete(st); continue; }
    const [a, b] = span(st, st.count, st.rowHeight);
    if (a !== st.from || b !== st.to) invalidate();
  }
}
window.addEventListener('scroll', onScroll, { passive: true, capture: true });
window.addEventListener('resize', onScroll, { passive: true });

export function table(o) {
  const st = local('table.' + o.name, { by: o.sort ? o.sort[0] : null, dir: o.sort ? o.sort[1] : 'desc' });
  const columns = o.columns.filter(Boolean);
  const active = columns.find((c) => c.key === st.by);
  const rows = o.presorted ? o.rows : sortRows(o.rows, active, st.dir);
  const key = o.key || ((r) => r.name);
  st.rowHeight = rem(o.rowHeight || 3.4);
  st.count = rows.length;
  if (!rows.length) return o.empty || h('p', { class: 'none' }, '没有符合条件的记录');

  const long = rows.length > WINDOW;
  let from = 0, to = rows.length;
  if (long) { [from, to] = span(st, rows.length, st.rowHeight); live.add(st); }
  st.from = from;
  st.to = to;

  const sortBy = (c) => () => st.set(st.by === c.key ? { dir: st.dir === 'asc' ? 'desc' : 'asc' }
    : { by: c.key, dir: c.first || (c.num ? 'desc' : 'asc') });

  function move(e, i) {
    if (e.target !== e.currentTarget) return;
    if ((e.key === 'Enter' || e.key === ' ') && o.onRow) { e.preventDefault(); o.onRow(rows[i], e.currentTarget); return; }
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10, Home: -Infinity, End: Infinity }[e.key];
    if (!step) return;
    e.preventDefault();
    const j = Math.max(0, Math.min(rows.length - 1, i + step));
    const row = st.body.querySelector(`[aria-rowindex="${j + 2}"]`);
    if (row) { row.focus({ preventScroll: true }); row.scrollIntoView({ block: 'nearest' }); return; }
    // Not drawn yet: scroll there first.
    const box = st.body.getBoundingClientRect();
    const scroller = st.body.closest('[data-scroll]') || document.scrollingElement;
    scroller.scrollBy(0, box.top + j * st.rowHeight - window.innerHeight / 2);
    requestAnimationFrame(() => {
      invalidate();
      after(() => { const r = st.body.querySelector(`[aria-rowindex="${j + 2}"]`); if (r) r.focus({ preventScroll: true }); });
    });
  }

  const cls = (c) => classes(c.num && 'num', c.hide && 'hide-' + c.hide, c.cls);
  const pad = (n, k) => n > 0 ? h('tr', { key: k, class: 'pad', 'aria-hidden': 'true' },
    h('td', { style: { height: n * st.rowHeight + 'px' } })) : null;

  return h('div', { class: classes('tablebox', o.class) },
    h('table', { class: classes('table', long && 'is-long', o.dense && 'is-dense'), 'aria-rowcount': rows.length + 1 },
      h('colgroup', null, columns.map((c) => h('col', { key: c.key, class: c.hide && 'hide-' + c.hide,
        style: c.width ? { width: c.width } : null }))),
      h('thead', null, h('tr', null, columns.map((c) => {
        // What the column means: over the whole head for the pointer, on the button for the keyboard.
        const on = st.by === c.key, tip = (c.tip || c.hint) && told(() => c.tip || { title: c.label, note: c.hint });
        return h('th', { key: c.key, scope: 'col', class: cls(c), onpointermove: tip && tip.onpointermove, onpointerleave: tip && tip.onpointerleave,
          'aria-sort': on ? (st.dir === 'asc' ? 'ascending' : 'descending') : null },
        c.sortable === false ? c.label : h('button', { type: 'button', class: classes('sort', on && 'is-on', on && 'is-' + st.dir),
          onclick: sortBy(c), onfocus: tip && tip.onfocus, onblur: tip && tip.onblur }, c.label));
      }))),
      h('tbody', { ref: (el) => { st.body = el; } },
        pad(from, 'top'),
        rows.slice(from, to).map((r, n) => {
          const i = from + n;
          return h('tr', {
            key: key(r), 'aria-rowindex': i + 2,
            class: classes(o.onRow && 'is-link', o.rowClass && o.rowClass(r), o.current !== undefined && o.current === key(r) && 'is-current'),
            // One stop for the Tab key; the arrow keys go from row to row.
            tabindex: o.onRow ? i === (st.at >= from && st.at < to ? st.at : from) ? 0 : -1 : null,
            onfocus: o.onRow ? () => { if (st.at !== i) st.set({ at: i }); } : null,
            onclick: o.onRow ? (e) => {
              // A selection of text in the row is not a click on it.
              const s = window.getSelection();
              if (s && !s.isCollapsed && e.currentTarget.contains(s.anchorNode)) return;
              if (e.target.closest('a, button, input, select')) return;
              o.onRow(r, e.currentTarget);
            } : null,
            onkeydown: o.onRow ? (e) => move(e, i) : null,
            onpointerenter: o.onHover ? () => o.onHover(r) : null,
            onpointerleave: o.onHover ? () => o.onHover(null) : null,
          }, columns.map((c) => {
            const v = c.cell ? c.cell(r) : r[c.key];
            return h('td', { key: c.key, class: cls(c) }, missing(v) ? DASH : v);
          }));
        }),
        pad(rows.length - to, 'end')),
      o.foot ? h('tfoot', null, h('tr', null, columns.map((c) => h('td', { key: c.key, class: cls(c) }, o.foot[c.key] ?? '')))) : null));
}
