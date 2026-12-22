/* From one page to the next: the same card travels there from where it was.
 *
 * A chart that shows cards as elements hands in their places, `const end = tracked(host, () => [[key, {x, y, w, h}], …])`, in the
 * pixels of its own element. When it puts its cards in place for the first time it asks `cameFrom(host)` where they stood on the
 * page before, puts them there, and then in their new places: the transitions of the style sheet do the rest. */

import { calm } from './core.js';

const charts = new Map();
let left = null;

export function tracked(host, places) {
  charts.set(host, places);
  return () => charts.delete(host);
}

/** Before another page is drawn: remember where every card is on the screen. Says whether there are any. */
export function rememberCards() {
  left = null;
  if (calm()) return false;
  const at = new Map();
  for (const [host, places] of charts) {
    const b = host.getBoundingClientRect();
    for (const [key, q] of places()) at.set(key, { x: b.left + q.x, y: b.top + q.y, w: q.w, h: q.h });
  }
  if (at.size) left = { t: performance.now(), at };
  return at.size > 0;
}

/** key → the place the card had, in the pixels of `host`; null when there is no page to come from. */
export function cameFrom(host) {
  if (!left || performance.now() - left.t > 1500) return null;
  const { at } = left, b = host.getBoundingClientRect();
  return (key) => { const q = at.get(key); return q ? { x: q.x - b.left, y: q.y - b.top, w: q.w, h: q.h } : null; };
}
