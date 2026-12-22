/* Who and what: the projects with their colours, and short names for the clusters.
 *
 * A project keeps its colour everywhere and for good: the backend gives it a slot (0 to 7), and the slot is the token.
 */

import { state } from './data.js';

const OTHER = { id: 'other', name: '其他', slot: null };
const known = new Map();          // every project any answer has named, so that older runs find theirs

function dress(p) {
  const s = p.slot === null || p.slot === undefined ? null : p.slot;
  return {
    id: p.id, name: p.name, slot: s,
    token: s === null ? '--px' : '--p' + s, color: s === null ? 'var(--px)' : `var(--p${s})`,
    trayToken: s === null ? '--tx' : '--t' + s, tray: s === null ? 'var(--tx)' : `var(--t${s})`,
  };
}

/** Take over the projects of an answer ({projects: [{id, name, slot}]}). */
export function learn(list) {
  for (const p of list || []) {
    const old = known.get(p.id);
    if (!old || old.name !== p.name || old.slot !== (p.slot ?? null)) known.set(p.id, dress(p));
  }
}

/** A project by its id: {id, name, slot, color, token, tray, trayToken}. */
export function project(id) {
  if (state.snap && state.snap !== seen) { seen = state.snap; learn(seen.projects); }
  return known.get(id) || dress(id && id !== 'other' ? { id, name: id, slot: null } : OTHER);
}
let seen = null;

/** The projects with work now or in the last day, by slot; 其他 comes last. */
export function projects() {
  const s = state.snap;
  return ((s && s.projects) || []).map((p) => Object.assign({}, p, project(p.id)));
}

/** Projects by slot, 其他 last: for lists that come from an answer. */
export const bySlot = (a, b) => (a.slot ?? 99) - (b.slot ?? 99) || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);

/* -------------------------------------------------------------- clusters */

const DROP = new Set(['computing', 'compute', 'gpu', 'cluster', 'pool', 'debug', 'mig']);

/** "compute_cluster_07x" → "07x", "debug-mig-cluster-07x" → "调试 MIG 07x". The full name goes into a title. */
export function clusterShort(name) {
  if (!name) return '未知';
  const words = String(name).split(/[-_\s]+/).filter(Boolean);
  const rest = words.filter((w) => !DROP.has(w.toLowerCase())).join('-');
  const low = words.map((w) => w.toLowerCase());
  const tag = low.includes('debug') ? (low.includes('mig') ? '调试 MIG' : '调试') : '';
  if (!rest) return tag || name;
  const short = rest.length <= 2 ? rest.toUpperCase() : rest;
  return tag ? tag + ' ' + short : rest.length <= 2 ? '集群 ' + short : short;
}
/** The same inside a sentence: a space only where a Chinese word meets another script. */
export function clusterWithin(name) {
  const s = clusterShort(name), wide = /[^\x00-\x7f]/;
  return (wide.test(s[0]) ? '' : ' ') + s + (wide.test(s[s.length - 1]) ? '' : ' ');
}
export const isDebug = (name) => /debug/i.test(name || '');

/** A sentence of the backend, with the clusters named as the pages name them. */
export function inShort(text) {
  let out = String(text || '');
  const names = [...new Set(((state.snap && state.snap.clusters) || []).flatMap((c) => [c.display_name, c.name]))].filter(Boolean).sort((a, b) => b.length - a.length);
  for (const name of names) {
    const short = clusterShort(name), wide = /[^\x00-\x7f]/;
    // Between two Chinese words the space goes with the name it stood beside.
    if (short !== name && out.includes(name)) out = out.replace(new RegExp(`(.?)( ?)${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![\\w-])`, 'g'), (m, before, gap) => before + (wide.test(before) && wide.test(short[0]) ? '' : gap) + short);
  }
  return out;
}

let toldOf = null, toldList = [];
/** What the backend noticed, in the words of the pages. */
export function insights() {
  const s = state.snap;
  if (s !== toldOf) { toldOf = s; toldList = ((s && s.insights) || []).map((x) => Object.assign({}, x, { title: inShort(x.title), body: inShort(x.body) })); }
  return toldList;
}
