/* How a cluster behaves right now: one word and one sign, the same on every page.
 *
 * moodOf(cluster) → {icon, word, tone}, the cluster as /api/spot gives it (mood, mood_text); tone is good, warn, crit or ''.
 * mood(cluster, class, compared) draws the sign and the word in one line. The size of the text around it decides how large both are. The word compares the
 * cluster with its own past; `compared` says so in the word itself, for places where nothing beside it does.
 */

import { thanOf } from '../core/advice.js';
import { classes, h } from '../core/dom.js';
import { icon } from './icons.js';

const MOOD = {
  easy: ['tick', '好抢', 'good'],
  normal: ['level', '正常', ''],
  hard: ['warning', '难抢', 'warn'],
  reclaiming: ['wave', '正在回收', 'crit'],
  unknown: ['none', '说不准', ''],
};

export function moodOf(cluster) {
  const [sign, word, tone] = MOOD[cluster && cluster.mood] || MOOD.unknown;
  return { icon: sign, word: (cluster && cluster.mood_text) || word, tone };
}

export function mood(cluster, cls, compared) {
  const m = moodOf(cluster), past = compared && (cluster.mood === 'easy' || cluster.mood === 'hard') && thanOf(cluster) ? '比平时' : '';
  return h('span', { class: classes('mood', m.tone && 'is-' + m.tone, cls) }, m.icon === 'none' ? null : icon(m.icon), past + m.word);
}
