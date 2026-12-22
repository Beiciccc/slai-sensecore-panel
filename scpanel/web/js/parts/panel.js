/* The panels a page is made of. A panel has a title, sometimes a sentence that says what is to be seen in it, tools at the
 * right end, and a menu with what can be done with its content: the same figures as a table, the picture, the rows. */

import { h, classes } from '../core/dom.js';
import { local } from '../core/app.js';
import { isNum, num } from '../core/format.js';
import { moreButton } from './pop.js';
import { copyPicture, saveRows, savePicture } from './share.js';

/**
 * panel({title, note, end, id, area, class, menu, table, name}, ...content)
 *   start: controls at the left end. note: beside the title. end: what stands at the right end of the title row.
 *   table: () => ({head: [text or {text, num: true}], rows: [[…]]}), the figures behind the chart. With it the panel can show
 *   them instead of the chart and save them; `name` is the name of the files.
 *   above: content that stays when the table is there.
 *   menu: more entries for the panel's menu. picture: false when a picture of the panel makes no sense.
 */
export function panel(o, ...content) {
  const id = o.id || o.name || (typeof o.title === 'string' ? o.title : 'panel');
  const st = local('panel.' + id, { table: false });
  const file = o.name || (typeof o.title === 'string' ? o.title : id);
  const own = () => document.getElementById('panel-' + id);
  const items = () => [
    o.table && { text: st.table ? '看图' : '看表格', icon: st.table ? 'chart' : 'table', run: () => st.set({ table: !st.table }) },
    o.table && { text: '导出 CSV', icon: 'save', run: () => { const t = o.table(); saveRows(file, t.head.map((c) => c.text || c), t.rows); } },
    o.table && o.picture !== false && 'line',
    o.picture !== false && { text: '复制图片', icon: 'copy', run: () => copyPicture(own()) },
    o.picture !== false && { text: '存为图片', icon: 'save', run: () => savePicture(own(), file) },
    ...(o.menu ? ['line', ...o.menu] : []),
  ].filter(Boolean);
  const has = o.table || o.menu || o.picture;
  return h('section', { key: o.key || id, id: 'panel-' + id, class: classes('panel', o.class), style: o.area ? { 'grid-area': o.area } : null, 'aria-label': typeof o.title === 'string' ? o.title : o.label },
    o.title || o.start || o.end || has ? h('header', { class: 'panel-head' },
      o.start || null, o.title ? h('h3', null, o.title) : null, o.note ? h('p', { class: 'panel-note' }, o.note) : null,
      h('div', { class: 'panel-end' }, o.end || null, has ? moreButton('more-' + id, items, { label: (typeof o.title === 'string' ? o.title : o.label || o.name || '') + '：更多' }) : null)) : null,
    o.above || null, st.table && o.table ? figures(o.table()) : content);
}

/** The figures of a chart as a plain table. */
function figures({ head, rows }) {
  const cols = head.map((c) => typeof c === 'string' ? { text: c } : c);
  const write = (v, c) => v === null || v === undefined || v === '' ? '—' : !isNum(v) ? String(v) : c.digits === undefined ? num(v, v % 1 ? 1 : 0) : num(v, c.digits, true);
  const isNumeric = (c, i) => c.num === undefined ? rows.some((r) => isNum(r[i])) : c.num;
  return h('div', { class: 'figures', tabindex: '0', 'data-scroll': true }, h('table', { class: 'table is-dense' },
    h('thead', null, h('tr', null, cols.map((c, i) => h('th', { key: i, scope: 'col', class: isNumeric(c, i) ? 'num' : '' }, c.text)))),
    h('tbody', null, rows.slice(0, 1000).map((r, k) => h('tr', { key: k }, cols.map((c, i) => h('td', { key: i, class: isNumeric(c, i) ? 'num' : '' }, write(r[i], c))))))),
    rows.length > 1000 ? h('p', { class: 'none' }, `表格只列出前 1,000 行，导出的 CSV 有全部 ${num(rows.length)} 行`) : null);
}
