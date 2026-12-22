/* How many cards a set of runs holds at any moment, for each part (a project, or everything that waits). */

import { lastAt } from './core.js';

/**
 * runs: [{from, until or null, gpus, n: cards when not the same as gpus, part}], parts: [id]. Returns {times, rows, all, most, at(t), over(t0, t1, n)}: from
 * times[i] on, rows[i][k] cards belong to parts[k], all[i] to all of them.
 */
export function levels(runs, parts) {
  const place = new Map(parts.map((id, i) => [id, i])), changes = [], times = [], rows = [], sum = parts.map(() => 0);
  for (const r of runs) {
    const k = place.get(r.part);
    if (k === undefined) continue;
    const n = r.n ?? r.gpus;
    changes.push([r.from, k, n]);
    if (r.until !== null) changes.push([r.until, k, -n]);
  }
  changes.sort((a, b) => a[0] - b[0]);
  for (const [t, k, d] of changes) {
    sum[k] += d;
    if (times.length && times[times.length - 1] === t) rows[rows.length - 1] = sum.slice();
    else { times.push(t); rows.push(sum.slice()); }
  }
  const all = rows.map((r) => r.reduce((a, b) => a + b, 0)), none = parts.map(() => 0), index = (t) => lastAt(times, t);
  return {
    times, rows, all, most: Math.max(0, ...all),
    /** The cards of every part at a moment. */
    at: (t) => { const i = index(t); return i < 0 ? none : rows[i]; },
    total: (t) => { const i = index(t); return i < 0 ? 0 : all[i]; },
    /** The highest total in each of n equal pieces of a range. */
    over(t0, t1, n) {
      const step = (t1 - t0) / n, out = [];
      for (let k = 0, i = index(t0); k < n; k++) {
        let top = i < 0 ? 0 : all[i];
        while (i + 1 < times.length && times[i + 1] < t0 + (k + 1) * step) { i++; if (all[i] > top) top = all[i]; }
        out.push(top);
      }
      return out;
    },
  };
}
