/* A plate with no cards in it: the empty places, and in the middle what is to be said about it.
 *
 * h(…) → sockets('现在没有卡在用', {note, action: {text, run}, lanes: true})      lanes: rows of time in the place of squares
 * Without a text there are only the places: the page is still being read.
 */

import { h, classes } from '../core/dom.js';
import { empty } from './bits.js';

export function sockets(text, { note, action, lanes, class: cls } = {}) {
  return h('div', { class: classes('sockets', lanes && 'is-lanes', cls) },
    lanes ? null : h('svg', { 'aria-hidden': 'true', width: '100%', height: '100%' },
      h('defs', null, h('pattern', { id: 'sockets', width: 40, height: 40, patternUnits: 'userSpaceOnUse' }, h('rect', { x: 0.5, y: 0.5, width: 35, height: 35, rx: 2 }))),
      h('rect', { class: 'field', width: '100%', height: '100%', fill: 'url(#sockets)' })),
    text ? empty(text, { note, action }) : null);
}
