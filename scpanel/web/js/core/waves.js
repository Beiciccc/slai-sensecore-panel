/* Reclaim waves: the platform takes many spot cards back within a few minutes. What is said about one is the same on every page. */

import { num, spanMin, when } from './format.js';
import { bySlot, clusterShort, project } from './names.js';
import { go } from './router.js';

/** Waves less than ten minutes apart on one cluster are one event for the reader, as long as it is not more than half an hour:
 *  [{key, t, t_end, cluster, letter, n, gpus, mine, projects: {id: cards of mine}, name}]. n is the number its flag shows: my cards, and waves
 *  that took none of them are left out; with `everybody` it counts all. */
export function wavesOf(list, everybody = false) {
  const out = [];
  for (const w of (list || []).slice().sort((a, b) => a.t - b.t)) {
    const mine = w.mine_gpus || 0, n = everybody ? w.gpus : mine;
    if (!n) continue;
    let l = out.filter((x) => x.cluster === w.cluster).pop();
    if (l && w.t - l.t_end < 600 && w.t_end - l.t <= 1800) { l.n += n; l.gpus += w.gpus; l.mine += mine; l.t_end = w.t_end; } else out.push(l = { key: w.cluster + ':' + w.t, t: w.t, t_end: w.t_end, cluster: w.cluster, letter: clusterShort(w.cluster).replace(/^集群 /, ''), n, gpus: w.gpus, mine, projects: {} });
    for (const id of Object.keys(w.projects || {})) l.projects[id] = (l.projects[id] || 0) + w.projects[id];
  }
  return out.map(named);
}

/** What is said of one; to be done again after its figures have changed. */
export const named = (w) => Object.assign(w, { name: `${clusterShort(w.cluster)} 收回 ${num(w.gpus)} 张，${!w.mine ? '没有我的' : w.mine === w.gpus ? '全是我的' : `其中我的 ${num(w.mine)} 张`}` });

/** The tooltip of a flag. `foot` is what a click does. */
export const waveTip = (w, foot = '点开看名单') => ({ title: `${when(w.t)} 回收潮`, at: w.t, note: w.name + (w.t_end - w.t > 300 ? `，持续 ${spanMin((w.t_end - w.t) / 60)}` : ''), foot,
  rows: Object.keys(w.projects).map(project).sort(bySlot).map((p) => ({ color: p.color, name: p.name, value: num(w.projects[p.id]) + ' 张' })) });

/** Which runs it hit, and what became of them: the list on 事件. */
export const openWave = (w) => go('events', { from: Math.floor(w.t), to: Math.ceil(Math.max(w.t_end, w.t + 60)), what: 'wave' });
