/* What stands in the place of pages that have nothing to draw yet: until the platform has answered for the first time first() of
 * pages/setup.js; and as long as nobody has said which account is mine, that this is missing. A page about my own work would say that there
 * is none, and that is not true. */

import { h } from '../core/dom.js';
import { state } from '../core/data.js';
import { go } from '../core/router.js';
import { fetched } from '../core/status.js';
import { empty } from './bits.js';

/* The pages that are empty without the list of jobs. */
const NEED = new Set(['overview', 'wall', 'timeline', 'usage', 'jobs', 'pool', 'clusters', 'spot', 'replay', 'members', 'events']);
export const tooEarly = (page) => NEED.has(page) && !!state.snap && !state.setup && !fetched('jobs_active');

/* The pages about my own work. 任务 and 事件 have everybody's as well, and ask by themselves. */
const MINE = new Set(['overview', 'wall', 'timeline', 'usage']);
export const nobody = () => !!state.snap && !state.setup && !state.snap.setup_required && !state.snap.config.user_name;
export const needsMe = (page) => MINE.has(page) && nobody();
/** What is said there. `other`: what can be seen without an account, {text, run}. */
export const whoAmI = (other = { text: '先看整个工作空间', run: () => go('clusters') }) => empty('没有填账号', { icon: 'members', note: '不填就分不出哪些任务和卡是我的', action: [{ text: '去填账号', run: () => go('settings', { section: 'connection' }) }, other] });
export const unnamed = () => h('section', { key: 'nobody', class: 'panel is-nobody' }, whoAmI());
