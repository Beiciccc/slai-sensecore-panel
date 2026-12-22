/* The notices I have taken note of ("知道了"): they are no longer counted and stand at the end of the list. One of them counts again when it has
 * got worse since, or when it was over for a while and has come back.
 *
 * Saved with the preferences, as the name of each in five letters and how bad it was, because the desktop windows lose their own storage.
 *
 * isSeen(notice)   see(notice, on)   forget(notices): called with every list of notices, drops what is over */

import { state } from './data.js';
import { now } from './format.js';
import { pref, setPref } from './prefs.js';

const ROOM = 256, OVER = 600, first = (text) => { const m = /\d+(\.\d+)?/.exec(text || ''); return m ? Number(m[0]) : 1; };
/* How bad a notice is, and by how much that must grow before it counts again. Of the others only that they are there counts. */
const many = (n) => [first(n.metric), 1], WORSE = { idle_cards: many, quick_fail: many, wave: many, left: many, overdue: (n) => [first(n.title), 1], queue_long: (n) => [first(n.title), 1], afs: (n) => { const a = (state.snap || {}).afs || {}; return [a.used_pct >= 100 ? 0 : -Math.min(14, a.days_to_full ?? (n.level === 'critical' ? 3 : 14)), 1]; }, hot: (n) => [first(n.metric), 3] };
const worse = (n) => (WORSE[n.kind] || (() => [0, 1]))(n);
const short = (id) => { let x = 2166136261; for (const c of String(id)) x = Math.imul(x ^ c.codePointAt(0), 16777619); return (x >>> 0).toString(36).padStart(5, '0').slice(-5); };

const saved = () => new Map(pref('seen', '').split(' ').filter((x) => /^[a-z0-9]{5}-?[\d.]+$/.test(x)).map((x) => [x.slice(0, 5), Number(x.slice(5))]));
function save(map) {
  const list = [...map].map(([id, bad]) => id + bad);
  while (list.join(' ').length > ROOM) list.pop();
  setPref('seen', list.join(' '));
}

export function isSeen(n) {
  const was = saved().get(short(n.id)), [bad, step] = worse(n);
  return was !== undefined && bad < was + step;
}

/** The newest stands first: the oldest one makes room when there are too many. */
export function see(n, on = true) {
  const map = saved(), id = short(n.id);
  map.delete(id);
  save(on ? new Map([[id, worse(n)[0]], ...map]) : map);
}

const gone = new Map();
export function forget(list) {
  const map = saved(), here = new Set(list.map((n) => short(n.id)));
  for (const id of gone.keys()) if (here.has(id) || !map.has(id)) gone.delete(id);
  let some = false;
  for (const id of [...map.keys()]) {
    if (here.has(id)) continue;
    if (!gone.has(id)) gone.set(id, now());
    else if (now() - gone.get(id) > OVER) { map.delete(id); some = true; }
  }
  if (some) save(map);
}
