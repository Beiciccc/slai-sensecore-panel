/* The drawings of the interface: one line weight on a grid of 18, solid shapes only where something is meant to look solid.
 *
 * Every drawing is path data. A string starting with "!" is filled, one with "=" is a heavy line, the others are lines.
 */

import { h, classes } from '../core/dom.js';

const box = (x, y, w, ht, r) => `M${x + r} ${y}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}v${ht - 2 * r}a${r} ${r} 0 0 1 ${-r} ${r}` +
  `h${2 * r - w}a${r} ${r} 0 0 1 ${-r} ${-r}v${2 * r - ht}a${r} ${r} 0 0 1 ${r} ${-r}z`;
const disc = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0z`;
const dot = (x, y, r = 1) => '!' + disc(x, y, r);

const DRAWN = {
  // pages
  overview: [box(2.3, 2.6, 7.6, 12.8, 2.4), box(12.4, 2.6, 3.4, 4.6, 1.5), box(12.4, 9.8, 3.4, 5.6, 1.5)],
  wall: ['M2.1 3.2v11.6', box(2.1, 4.6, 13.8, 7.8, 2), disc(9.7, 8.5, 2), 'M5.6 12.6v1.8M8.6 12.6v1.8M11.6 12.6v1.8'],
  timeline: ['=M2.6 4.4h6.2M6.4 9h8.6M3.8 13.6h6.6'],
  usage: ['=M3.6 14.4v-3.8M9 14.4V7.2M14.4 14.4V3.6'],
  jobs: [box(2.4, 2.7, 4.3, 4.3, 1.4), box(2.4, 11, 4.3, 4.3, 1.4), 'M9.8 4.9h5.8M9.8 13.1h5.8'],
  pool: [box(2.3, 2.3, 7.6, 7.6, 2.1), box(8.1, 8.1, 7.6, 7.6, 2.1), 'M12.6 3.2h1.1a1.6 1.6 0 0 1 1.6 1.6v1.1M5.4 14.8H4.3a1.6 1.6 0 0 1-1.6-1.6v-1.1'],
  clusters: [box(2.6, 3, 12.8, 5, 1.5), box(2.6, 10, 12.8, 5, 1.5), dot(5.5, 5.5, 0.9), dot(5.5, 12.5, 0.9), 'M9 5.5h3.4M9 12.5h3.4'],
  spot: ['M3.2 2.9v5.9a5.8 5.8 0 0 0 11.6 0V2.9h-3.7v5.9a2.1 2.1 0 0 1-4.2 0V2.9zM3.2 6.1h3.7M11.1 6.1h3.7'],
  replay: ['M3.4 5.4A6.6 6.6 0 1 1 2.4 9.6', 'M3 2.2v3.5h3.5', '!M7.5 6.3v5.4L12 9z'],
  members: [disc(6.7, 6.2, 2.6), 'M2 15c.3-2.8 2.2-4.4 4.7-4.4s4.4 1.6 4.7 4.4', 'M11.7 3.9a2.5 2.5 0 0 1 0 4.6M13.5 11.1c1.4.6 2.3 2 2.5 3.9'],
  cci: ['M9 2.3l5.9 3.3v6.8L9 15.7l-5.9-3.3V5.6z', 'M3.3 5.7L9 8.9l5.7-3.2M9 8.9v6.6'],
  storage: ['M3.2 4.6c0-1.2 2.6-2.1 5.8-2.1s5.8.9 5.8 2.1-2.6 2.1-5.8 2.1-5.8-.9-5.8-2.1z', 'M3.2 4.6v8.8c0 1.2 2.6 2.1 5.8 2.1s5.8-.9 5.8-2.1V4.6',
    'M3.2 9c0 1.2 2.6 2.1 5.8 2.1s5.8-.9 5.8-2.1'],
  events: ['M1.9 9.4h3.2l2.1-5.6 3.4 10.4 2.1-4.8h3.4'],
  settings: ['M2.4 5.4h5.2M12.2 5.4h3.4M2.4 12.6h2.2M9.2 12.6h6.4', disc(9.9, 5.4, 2.1), disc(6.9, 12.6, 2.1)],
  report: ['M4.6 2.4h6l3 3v10.2h-9z', 'M7 8.6h4.2M7 11.8h4.2'],
  board: [box(2.2, 3, 13.6, 9.2, 1.6), 'M6.2 15.4h5.6'],

  // acting
  search: [disc(7.8, 7.8, 4.9), 'M11.5 11.5l3.9 3.9'],
  refresh: ['M15 9.3A6 6 0 1 1 13.3 4.8', 'M15.3 2.3v3.5h-3.5'],
  sun: [disc(9, 9, 3), 'M9 1.8v1.6M9 14.6v1.6M1.8 9h1.6M14.6 9h1.6M3.9 3.9L5 5M13 13l1.1 1.1M3.9 14.1L5 13M13 5l1.1-1.1'],
  moon: ['M15 10.8A6.4 6.4 0 0 1 7.2 3a6.4 6.4 0 1 0 7.8 7.8z'],
  auto: [disc(9, 9, 6.2), '!M9 2.8a6.2 6.2 0 0 1 0 12.4z'],
  chevron: ['M5.2 7.2L9 11l3.8-3.8'],
  right: ['M7.2 5.2L11 9l-3.8 3.8'],
  left: ['M10.8 5.2L7 9l3.8 3.8'],
  arrow: ['M3.4 9h11M10.4 5l4 4-4 4'],
  back: ['M14.6 9h-11M7.6 5l-4 4 4 4'],
  out: ['M7.4 3.8H3.8v10.4h10.4v-3.6M10.4 3.4h4.2v4.2M14.2 3.8L8.4 9.6'],
  close: ['M4.6 4.6l8.8 8.8M13.4 4.6l-8.8 8.8'],
  copy: [box(6.2, 6.2, 8.8, 8.8, 1.8), 'M11.8 3.4H4.9c-.9 0-1.6.7-1.6 1.6v6.8'],
  save: ['M9 2.8v8.2M5.6 7.9L9 11.3l3.4-3.4', 'M3 12.6v1.2c0 .8.6 1.4 1.4 1.4h9.2c.8 0 1.4-.6 1.4-1.4v-1.2'],
  print: ['M5.4 6.4V3h7.2v3.4', 'M5.4 12.6H4c-.8 0-1.4-.6-1.4-1.4V7.8c0-.8.6-1.4 1.4-1.4h10c.8 0 1.4.6 1.4 1.4v3.4c0 .8-.6 1.4-1.4 1.4h-1.4', box(5.4, 10.2, 7.2, 5, .6)],
  play: ['!M5.6 3.6v10.8L14.4 9z'],
  pause: ['!' + box(4.9, 3.8, 2.9, 10.4, 0.9), '!' + box(10.2, 3.8, 2.9, 10.4, 0.9)],
  first: ['M4.4 4.2v9.6', '!M13.8 4v10L6.4 9z'],
  last: ['M13.6 4.2v9.6', '!M4.2 4v10L11.6 9z'],
  full: ['M3 6.6V3h3.6M15 6.6V3h-3.6M3 11.4V15h3.6M15 11.4V15h-3.6'],
  filter: ['M2.8 4.4h12.4M5.2 9h7.6M7.6 13.6h2.8'],
  help: [disc(9, 9, 6.4), 'M7.2 7.3c.1-1 .8-1.7 1.9-1.7s1.9.7 1.9 1.6c0 1.4-2 1.4-2 2.9', dot(9, 12.5, 0.85)],
  keys: [box(1.8, 4.6, 14.4, 8.8, 1.8), 'M4.8 7.6h.01M7.6 7.6h.01M10.4 7.6h.01M13.2 7.6h.01M6 10.6h6'],
  more: [dot(4, 9, 1.2), dot(9, 9, 1.2), dot(14, 9, 1.2)],
  plus: ['M9 3.6v10.8M3.6 9h10.8'],
  minus: ['M3.6 9h10.8'],
  tick: ['M3.6 9.6l3.6 3.6 7.2-8'],
  level: ['M3.4 6.8h11.2M3.4 11.2h11.2'],
  edit: ['M11.6 3.2l3.2 3.2L6.4 14.8H3.2v-3.2z'],
  bin: ['M3.2 5h11.6M7 5V3.2h4V5M4.6 5l.7 9.8h7.4l.7-9.8'],
  side: [box(2.4, 3.2, 13.2, 11.6, 2), 'M7 3.4v11.2'],
  table: [box(2.4, 3.2, 13.2, 11.6, 1.8), 'M2.6 7.2h12.8M7.4 7.4v7.2'],
  chart: ['M2.8 12.8l4-4.4 3 2.6 5.4-6'],
  up: ['M9 14.4V4M4.8 8.2L9 4l4.2 4.2'],
  down: ['M9 3.6V14M4.8 9.8L9 14l4.2-4.2'],
  pin: ['M6.2 2.8h5.6M7 2.8v4.4L4.8 10.4h8.4L11 7.2V2.8M9 10.4v5'],
  follow: ['M9 2.6v8.6M5.4 7.8L9 11.4l3.6-3.6M3.6 15h10.8'],
  wrap: ['M2.8 4.4h12.4M2.8 9h10a2.3 2.3 0 0 1 0 4.6H9.4M11.2 11.6l-2 2 2 2M2.8 13.6h3.4'],
  link: ['M7.6 10.4l2.8-2.8M8.2 5.4l1.5-1.5a3 3 0 0 1 4.4 4.4l-1.5 1.5M9.8 12.6l-1.5 1.5a3 3 0 0 1-4.4-4.4l1.5-1.5'],
  bell: ['M4.4 12.6V8.2a4.6 4.6 0 0 1 9.2 0v4.4l1 1.2H3.4z', 'M7.6 15.6h2.8'],
  log: [box(2.4, 3, 13.2, 12, 1.8), 'M5.4 7l2 2-2 2M9.4 11.4h3.2'],
  card: [box(1.8, 5, 14.4, 7.6, 1.6), disc(10.4, 8.8, 2), 'M4.6 12.8v1.8M7.4 12.8v1.8M4.4 7.4v2.8'],
  temp: ['M7.2 10.2V4.3a1.8 1.8 0 0 1 3.6 0v5.9a3.2 3.2 0 1 1-3.6 0z', dot(9, 12.7, 1.3)],
  // many cards are being taken at a time; one triangle is one card (taken, below), and one on a pole is a wave in the charts
  wave: ['!M1.6 3h7L5.1 8.6zM9.4 3h7l-3.5 5.6zM5.5 9.8h7L9 15.4z'],

  flag: ['!M4 2.6h10L9 9.4z', '=M9 8.6v7.2'],

  // how a run ended
  done: ['M4 9.4l3.4 3.4L14 5.4'],
  failed: ['M5 5l8 8M13 5l-8 8'],
  taken: ['!M3.6 5.4h10.8L9 12.8z'],                  // the mark in the place of the card, and at the end of its line
  stopped: ['!' + box(3.6, 6.8, 10.8, 4.4, 1.2)],        // as it stands on 事件 and at the end of its line
  running: ['!' + box(2.8, 2.8, 12.4, 12.4, 3.4)],
  queued: [box(3.6, 3.6, 10.8, 10.8, 2.6)],

  // what a card does that does not work
  ring: [disc(9, 9, 5)],
  fresh: ['M6.6 4.6v8.8L13.4 9z'],                    // it has only just begun
  halt: ['=M6.3 4.8v8.4M11.7 4.8v8.4'],

  // states: the shape alone says how bad it is
  critical: ['!M6.2 1.9h5.6l4.3 4.3v5.6l-4.3 4.3H6.2l-4.3-4.3V6.2z'],
  warning: ['!M9 1.9c.5 0 .9.2 1.2.7l6 10.9c.5.9-.1 2-1.2 2H3c-1.1 0-1.7-1.1-1.2-2l6-10.9c.3-.5.7-.7 1.2-.7z'],
  good: ['!' + disc(9, 9, 6.9)],
  info: [disc(9, 9, 6.4)],
  none: ['M9 3.6a5.4 5.4 0 0 1 3.8 1.6M14.4 9a5.4 5.4 0 0 1-1.6 3.8M9 14.4a5.4 5.4 0 0 1-3.8-1.6M3.6 9a5.4 5.4 0 0 1 1.6-3.8'],
};

// What is drawn on top of a filled state, in the colour of the surface behind it.
const MARK = {
  critical: ['M9 5.2v4.4', 'M9 12.5h.01'],
  warning: ['M9 6.4v3.8', 'M9 12.9h.01'],
  good: ['M5.9 9.3l2.2 2.2 4.1-4.7'],
};
const INK = { info: ['M9 8.4v4', 'M9 5.7h.01'] };

const kept = new Map();

/** A drawing by name. It is decoration: the text beside it carries the meaning, or `label` does. */
export function icon(name, cls, label) {
  const at = name + '|' + (cls || '') + '|' + (label || '');
  let v = kept.get(at);
  if (!v) {
    const parts = DRAWN[name] || DRAWN.none;
    v = h('svg', { class: classes('ic', cls), viewBox: '0 0 18 18', role: label ? 'img' : undefined, 'aria-label': label, 'aria-hidden': label ? undefined : 'true' },
      parts.map((d) => d[0] === '!' ? h('path', { class: 'f', d: d.slice(1) }) : d[0] === '=' ? h('path', { class: 'w', d: d.slice(1) }) : h('path', { d })),
      (MARK[name] || []).map((d) => h('path', { class: 'on', d })),
      (INK[name] || []).map((d) => h('path', { d })));
    kept.set(at, v);
  }
  // The same drawing can stand in several places, so every place gets a node of its own.
  return { tag: v.tag, props: v.props, kids: v.kids.map((k) => ({ tag: k.tag, props: k.props, kids: [], key: undefined, el: null })), key: undefined, el: null };
}

