/* Whether what is on screen can be trusted: the state of the connection, of the data sources and of the history. */

import { link } from './api.js';
import { clock, isNum, now, num, stamp } from './format.js';
import { renew, state, trouble } from './data.js';

export const SOURCES = { jobs_active: '活跃任务', jobs_recent: '新任务', cci: 'CCI 容器', afs: 'AFS 用量' };
export const ERROR_KINDS = { not_found: '不存在', too_large: '结果太大', rate_limited: '请求太频繁', auth: '认证失败', timeout: '超时', not_installed: '没找到 sco', server: '平台出错', forbidden_command: '命令不允许' };

/** Whether the platform knows the account and refuses it: 403, and not for want of a sign-in. */
export const isBarred = (kind, text) => kind === 'auth' && /\b403\b|forbidden|permission denied/i.test(text) && !/signature|access.?key|credential/i.test(text);
/** The kind of a failure in words, or nothing for one that has none. */
export const kindOf = (kind, text) => isBarred(kind, text) ? '没有权限' : ERROR_KINDS[kind];

/* Why the cards of a node could not be read. */
const READ_ERRORS = { unsupported: '这台电脑读不了', login: '进不了容器', no_nvidia_smi: '容器里没有 nvidia-smi', smi_error: 'nvidia-smi 出错', parse: '读数看不懂', not_found: '容器已经不在', workers: '取不到容器名单' };
export const whyUnread = (kind) => READ_ERRORS[kind] || ERROR_KINDS[kind] || '平台出错';
/** The same for a round, as it counts them: "超时 3 个，进不了容器 1 个". */
export const whyMissed = (errors) => Object.entries(errors || {}).filter(([, n]) => n > 0).sort(([, a], [, b]) => b - a).map(([kind, n]) => `${whyUnread(kind)} ${num(n)} 个`).join('，');

/** {state, text}: the one word in the title bar. States: ok, pending, stale, error, down, auth, setup. */
export function status() {
  if (link.expired) return { state: 'auth', text: '会话过期' };
  if (link.down) return { state: 'down', text: link.down.network ? '后端无响应' : '后端出错' };
  const s = state.snap;
  if (!s) return { state: 'pending', text: '连接中' };
  if (s.setup_required) return { state: 'setup', text: '未设置' };
  const src = s.sources.jobs_active;
  if (src.ok === false && (src.updated_at === null || (src.fails || 0) >= 3 || src.error_kind === 'auth' || src.error_kind === 'not_installed')) return { state: 'error', text: '采集出错' };
  if (src.ok === null || src.ok === undefined) return { state: 'pending', text: '首次采集中' };
  if (s.stopped || src.ok !== true || Object.keys(s.sources).some((k) => s.sources[k].stale)) return { state: 'stale', text: '数据过期' };
  const b = backfill();
  if (b && !b.done) return b.error ? { state: 'stale', text: '回填失败' } : { state: 'pending', text: '回填历史中' };
  return { state: 'ok', text: '实时' };
}

export function backfill() {
  const src = state.snap && state.snap.sources ? state.snap.sources.jobs_recent : null;
  return (src && src.backfill) || null;
}

/** Whether a source has ever answered. */
export const fetched = (name) => { const s = state.snap; return !!(s && s.sources && s.sources[name] && isNum(s.sources[name].updated_at)); };

/** Why figures over the last `hours` hours may be too small; null when they are complete. */
export function partial(hours) {
  const s = state.snap, src = s && s.sources ? s.sources.jobs_recent : null;
  if (!src || s.setup_required || !fetched('jobs_active')) return null;
  const b = src.backfill;
  if (b && !b.done) return b.error ? '历史回填失败，数字还不完整，5 分钟后再试' : `历史回填中，已取 ${b.pages || 0} 页，数字还不完整`;
  if (isNum(src.coverage_from) && isNum(hours) && now() - hours * 3600 < src.coverage_from - 600) return `本机只有 ${stamp(src.coverage_from)} 以后的任务记录，数字可能偏小`;
  return null;
}

/** The strip above the page: {level, title, text}, or null. */
export function banner() {
  const again = '会话过期了，从应用菜单或终端给出的链接重新打开', old = state.snap ? '下面是最后一次取到的数据' : '';
  if (link.expired) return { level: 'critical', title: again, text: ['后端可能已经重启', old].filter(Boolean).join('，') };
  if (link.down) return { level: 'critical', title: link.down.network ? '连不上本机后端' : link.down.message, text: [old, '面板会自动再试'].filter(Boolean).join('，') };
  if (link.readonly) return { level: 'warning', title: again, text: '页面仍会更新，但暂时不能保存设置或手动刷新' };
  const t = trouble();
  if (!t) return null;
  return { level: t.blank ? 'critical' : 'warning', title: t.message, text: t.blank ? '历史和曲线暂时画不出来，现在的卡和排队照常更新' : `历史和曲线停在 ${clock(t.at / 1000)}，面板会自动再试`, action: { text: '再试一次', run: () => renew() } };
}
/** Whether the strip above the page already gives this reason. */
export const saidAbove = (message) => { const b = banner(); return !!b && (b.title === message || (!!link.down && !!link.down.network)); };
