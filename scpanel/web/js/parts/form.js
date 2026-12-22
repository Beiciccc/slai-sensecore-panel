/* The settings: what they are called, what has been typed and is not saved, and their rows.
 *
 * A setting is named by its key in the configuration ('gpu.interval_seconds') and described in FIELDS. What is typed stays
 * here, apart from the answers of the backend, until it is saved or given up: a new snapshot, another page or a save that
 * failed cannot lose it. Only what differs from the saved value counts as changed, and only that is sent.
 *
 *   config()                 the saved configuration, as use() gives an answer; called once in every render
 *   there(key), nameOf(key)  whether the backend has this setting at all, and what it is called
 *   value(key), change(key, v)   what the control holds
 *   row(key, known), fold(id, keys)   a setting with its name, control and error; the rarely used ones behind one line
 *   line(at, end, note)      a row that is no setting of the backend
 *   unsaved(keys), save(groups), discard(), fault(key, text)
 *   SECTIONS, findable()     which row stands where; all of them for a search: go('settings', {section, at}) leads to one
 *   runCheck(), checked, detailOf(result), remedy(result)   the self-check, and what to do about a result that is not good
 *   cureOf(source), command(line)   the same for a source that does not answer; a line for a terminal
 *
 * On a page the rows stand in a <form>, whose submit saves.
 */

import { h, classes } from '../core/dom.js';
import { after, invalidate, local } from '../core/app.js';
import { api, post } from '../core/api.js';
import { composing, keyed } from '../core/keys.js';
import { loadSnapshot, renew, use } from '../core/data.js';
import { listed, now, num, spanMin } from '../core/format.js';
import { scoLine } from '../core/runs.js';
import { isBarred, kindOf } from '../core/status.js';
import { button, seg, toggle } from './controls.js';
import { icon } from './icons.js';
import { copyText } from './share.js';
import { toast } from './toast.js';

/* ------------------------------------------------------------- what can be set */

const NAME = { max: 128, re: /^[A-Za-z0-9._/-]*$/, bad: '只能有字母、数字和 . _ / -' };
const AOSS = 'sensecoreapi-oss.cn';
const number = (name, min, max, dflt, unit, o) => Object.assign({ kind: 'number', name, min, max, dflt, unit }, o);
const text = (name, ...o) => Object.assign({ kind: 'text', name, dflt: '' }, ...o);
const flag = (name, dflt, o) => Object.assign({ kind: 'switch', name, dflt }, o);

/* `name` is what the backend calls it too (config._LABELS), and how its messages about it begin. `empty`: what applies while a text is empty,
 * `like` an example, `note` a sentence under the name: a text, or a function of what is typed and what is saved; `words` what else
 * somebody may look for. `check` finds a mistake before the backend does: it gives a sentence, or nothing. */
export const FIELDS = {
  projects: { kind: 'own', name: '项目', dflt: [], send: (list) => list.filter(begun).map(ruleOf), check: checkRules },

  workspace: text('工作空间', NAME, { need: '要填工作空间', like: 'demo-ws', words: '换一个空间 切换', note: (v, was) => !was ? '平台控制台里的英文名，不是显示名' : v !== was ? '换了以后，本机缓存的任务会清空，再从头取一遍历史' : null }),
  user_name: text('账号', NAME, { like: 'L900000001', words: '用户名 我是谁 我的任务', note: (v, was) => (was ? '' : '登录平台用的用户名，') + '不填就分不出哪些任务是我的' }),
  reserved_quota_gpus: number('标准卡', 0, 1024, 1, '张', { words: '配额 固定的卡 预留', note: '我能用几张不会被收回的卡，0 表示没有' }),
  sco_path: text('sco 的位置', { max: 1024, wide: true, empty: '自动查找', words: '路径 找不到 命令行', note: '自动找不到时才要填。先看 SCO_PATH，再看 ~/.sco/bin 和 PATH' }),
  profile: text('sco 的配置名', { max: 64, re: /^([A-Za-z0-9][A-Za-z0-9._-]*)?$/, bad: '只能有字母、数字和 . _ -，不能以符号开头', empty: '默认的那一份', words: '多个账号' }),
  afs_volume_id: text('AFS 卷', { max: 64, wide: true, re: /^[0-9A-Fa-f-]*$/, bad: '只能是卷的 ID，由 0–9、a–f 和短横线组成', empty: '从任务里识别', words: '存储' }),
  afs_dir: text('AFS 目录', NAME, { empty: '/账号', words: '存储 文件夹' }),

  poll_seconds: number('任务多久取一次', 15, 600, 30, '秒', { words: '刷新 更新 频率 间隔' }),
  retention_days: number('保留记录', 1, 90, 14, '天', { words: '存多久 历史 清理 删除 数据', note: '更早的任务、读数和事件从本机删掉。每天用了多少卡时另外记着，留一年' }),
  show_other_users: flag('显示其他成员', true, { words: '别人 其他人 隐藏 隐私', note: '关掉以后，任务、成员和 CCI 只有我自己的，集群页不写别人的名字' }),
  'logs.enabled': flag('任务日志', true, { words: '输出 log', note: '打开日志时才读，不存到本机' }),
  'pool.enabled': flag('卡池', true, { words: '借卡 调度器', note: '几个程序共用一批卡时，看谁的卡在跑谁的任务。没有就不出现' }),
  port: number('端口', 0, 65535, 8765, '', { words: '网址 地址 port', note: '下次从命令行启动时用，0 表示随机' }),
  'pool.dir': text('卡池目录', { max: 1024, wide: true, empty: '默认位置', words: '借卡 调度器 路径', note: '共用卡池的程序把状态写在那里' }),
  history_hours: number('近期任务', 1, 72, 24, '小时', { words: '历史 导出 结束的任务', note: '导出“结束的任务”时，往回算多久。第一次启动时，历史也取这么久，再加一天' }),
  ui_refresh_seconds: number('页面多久更新一次', 2, 600, 5, '秒', { words: '刷新 界面 间隔', note: '只问本机，不多调用 sco' }),
  cci_poll_seconds: number('CCI 容器多久取一次', 30, 3600, 60, '秒', { words: '刷新 间隔' }),
  afs_poll_seconds: number('AFS 用量多久取一次', 60, 86400, 300, '秒', { words: '刷新 存储 间隔' }),

  'gpu.enabled': flag('读显卡', true, { words: '利用率 显存 采样 gpu', note: '在我正在跑的任务里运行 nvidia-smi，只读' }),
  'gpu.interval_seconds': number('多久读一轮', 120, 86400, 300, '秒', { words: '利用率 刷新 间隔 频率', note: '一轮读得久时，下一轮会往后推' }),
  'gpu.concurrency': number('同时读几个任务', 1, 6, 3, '个', { words: '并发 节点' }),
  'gpu.max_nodes': number('一轮最多读几个任务', 1, 1000, 64, '个', { words: '上限 节点', note: '更多时轮流读，最久没读的先读' }),
  'gpu.timeout_seconds': number('一个任务最久等多久', 20, 300, 45, '秒', { words: '超时 节点', note: '平常 12 秒左右，一半花在登录上' }),

  'aoss.enabled': flag('扫描存储桶', false, { words: 's3 bucket 用量', note: '只列出对象的大小，每一页算一次请求' }),
  'aoss.buckets': { kind: 'list', name: '存储桶', dflt: [], like: 'my-bucket', split: /[,，\n]+/, words: 'bucket 文件夹', note: '只看其中一个文件夹时，写成“桶名/文件夹”', check: checkBuckets },
  'aoss.poll_seconds': number('多久扫描一次', 300, 86400, 1800, '秒', { words: '刷新 间隔' }),
  'aoss.max_pages': number('一个桶最多列几页', 1, 1000, 40, '页', { words: '请求 上限', note: '一页 1,000 个对象，一轮列不完时隔一分钟左右接着列' }),
  'aoss.endpoint': text('地址', { max: 1024, wide: true, dflt: `https://aoss.cn-sh-01b.${AOSS}`, need: '要填地址', words: 'endpoint 网址 内网', check: checkAddress, note: (v) => /^https?:\/\/aoss-internal\./i.test(v) ? '内网地址，只在平台里面能用' : null }),
  'aoss.region': text('区域', { max: 32, dflt: 'cn-sh-01b', need: '要填区域', words: 'region', re: /^[a-z0-9][a-z0-9-]*$/, bad: '只能有小写字母、数字和短横线，比如 cn-sh-01b' }),
  'aoss.path_style': flag('用路径方式访问', false, { words: '证书 path', note: '证书校验失败时可以试试' }),
  'aoss.credentials_file': text('凭据文件', { max: 1024, wide: true, empty: '数据目录里的 aoss_credentials', words: '密钥 accesskey 路径', note: '和 AWS 的凭据文件一个格式' }),
  'aoss.profile': text('凭据里的一节', { max: 64, dflt: 'default', need: '要填名字，一般是 default', words: 'profile 密钥', re: /^[A-Za-z0-9][A-Za-z0-9._-]*$/, bad: '只能有字母、数字和 . _ -，不能以符号开头' }),

  'notify.enabled': flag('系统通知', true, { words: '关掉通知 静音 弹窗 提醒', note: '只说我自己的任务和存储。关掉以后，事件页照样记录' }),
  'notify.digest': { kind: 'choice', name: '怎么发', dflt: 'each', options: [['each', '逐条'], ['10min', '十分钟一条'], ['waves', '回收潮和失败']], words: '通知太多 合并 汇总 打扰', note: '一次回收潮合成一条，十分钟后没有再排队的再说一次' },
  'notify.job_running': flag('任务开跑', true, { words: '提醒 开始 启动' }),
  'notify.job_finished': flag('任务跑完或停掉', true, { words: '提醒 完成 结束' }),
  'notify.job_reclaimed': flag('被收回', true, { words: '提醒 抢占 回收潮 收走' }),
  'notify.job_failed': flag(() => there('notify.job_reclaimed') ? '任务失败' : '任务失败或被收回', true, { words: '提醒 报错 出错 挂了' }),
  'notify.queue_long_minutes': number('等得太久', 0, 10080, 120, '分钟', { off: '不提醒', words: '提醒 排队太久 等待', note: '有请求等得比这更久时提醒' }),
  'notify.reserved_idle_minutes': number('标准卡空着', 0, 1440, 10, '分钟', { words: '提醒 空闲 浪费', note: '不会被收回的那张卡，超过这么久没有任务在用' }),
  'notify.gpu_idle': flag('有卡没在算', true, { words: '提醒 空闲 空着 闲着 卡住 利用率低', note: '我的任务占着卡，但利用率一直低于 5%' }),
  'notify.afs_warn_pct': number('AFS 快满', 1, 100, 90, '%', { words: '提醒 存储 写满 空间 配额', note: '提醒一次，降下 5 个百分点以后再算' }),
  'notify.source_error_cycles': number('连续取不到数据', 1, 100, 3, '轮', { words: '提醒 断线 连不上 出错' }),
};

/* The page 设置. `keys`: the settings of a section, which are saved together, `more` the rarely used ones among them, `lines` the rows
 * that are no setting of the backend: [what the address calls them, name, more words]. */
export const SECTIONS = [
  { id: 'projects', title: '项目', words: '前缀 开头 归类 分组 改名 颜色 其他', keys: ['projects'] },
  { id: 'connection', title: '连接', words: 'sco 登录', keys: ['workspace', 'user_name', 'reserved_quota_gpus'], more: ['sco_path', 'profile', 'afs_volume_id', 'afs_dir'] },
  { id: 'collect', title: '采集', words: '轮询', keys: ['poll_seconds', 'retention_days', 'show_other_users', 'logs.enabled', 'pool.enabled'], more: ['port', 'pool.dir', 'history_hours', 'ui_refresh_seconds', 'cci_poll_seconds', 'afs_poll_seconds'] },
  { id: 'cards', title: '显卡采样', words: 'gpu', keys: ['gpu.enabled', 'gpu.interval_seconds'], more: ['gpu.concurrency', 'gpu.max_nodes', 'gpu.timeout_seconds'] },
  { id: 'store', title: '对象存储', words: 'aoss', keys: ['aoss.enabled', 'aoss.buckets'], lines: [['aoss.key', '凭据', '密钥 accesskey ak sk']], more: ['aoss.poll_seconds', 'aoss.max_pages', 'aoss.endpoint', 'aoss.region', 'aoss.path_style', 'aoss.credentials_file', 'aoss.profile'] },
  { id: 'notify', title: '通知', words: '提醒 发一条试试', keys: ['notify.enabled', 'notify.digest', 'notify.job_running', 'notify.job_finished', 'notify.job_reclaimed', 'notify.job_failed', 'notify.queue_long_minutes', 'notify.reserved_idle_minutes', 'notify.gpu_idle', 'notify.afs_warn_pct', 'notify.source_error_cycles'] },
  { id: 'look', title: '外观', words: '样子', lines: [['look.theme', '颜色', '主题 深色 浅色 黑 白 夜间'], ['look.side', '侧栏', '菜单 左边 收起 图标']] },
  { id: 'check', title: '自检', words: '检查 诊断 doctor', lines: [['check.run', '从 sco 到数据目录走一遍', '出问题 连不上 没有数据']] },
  { id: 'export', title: '导出', words: 'csv json excel 表格 下载', lines: [['export.active', '在跑和在排队的任务', ''], ['export.recent', '结束的任务', '历史 跑完'], ['export.users', '成员', '每人'], ['export.clusters', '集群', '']] },
  { id: 'about', title: '关于', words: '版本 python', lines: [['about.reads', '只读', '安全 权限 会不会停掉任务'], ['about.data', '数据目录', '存在哪里 数据库 文件'], ['about.repo', '代码仓库', 'github 源码 更新']] },
];

/** A line of the project rules nothing has been written into is not sent. */
export const begun = (r) => !!(r.id || r.name.trim() || r.prefixes.length);

/** A project rule as the backend stores it: nothing of what the editor adds. */
function ruleOf(r) {
  const out = { name: r.name.trim(), prefixes: r.prefixes };
  if (r.id) out.id = r.id;
  if (r.slot !== undefined && r.slot !== null) out.slot = r.slot;
  return out;
}

/* A message about a rule begins as the backend's do, with the number of the rule, so that both find their line. */
function checkRules(list) {
  const rules = list.filter(begun), at = rules.findIndex((r) => !r.name.trim() || !r.prefixes.length || r.prefixes.length > 8 || r.prefixes.some((p) => !/^[A-Za-z0-9._-]{1,40}$/.test(p)));
  if (rules.length > 24) return '项目最多 24 个';
  if (at < 0) return '';
  const r = rules[at], odd = r.prefixes.find((p) => !/^[A-Za-z0-9._-]{1,40}$/.test(p));
  return `项目 ${at + 1} ` + (!r.name.trim() ? '的名称还没有填' : !r.prefixes.length ? '至少要有一个开头' : odd ? `的开头“${odd}”不能用，只能有字母、数字和 . _ -` : '的开头最多 8 个');
}

function checkBuckets(list) {
  const odd = list.find((b) => { const [name] = b.split('/'); return !/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(name) || /\.\.|\.-|-\./.test(name); });
  return odd ? `“${odd.split('/')[0]}”不是桶的名字，要 3 到 63 个小写字母、数字、点或短横线` : list.length > 8 ? '最多 8 个' : '';
}

function checkAddress(v) {
  const m = /^https:\/\/([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::\d{1,5})?\/?$/i.exec(v);
  return !m ? `要以 https:// 开头，后面不带路径，比如 https://aoss.cn-sh-01b.${AOSS}` : !('.' + m[1].toLowerCase()).endsWith('.' + AOSS) ? `在这里只能填 ${AOSS} 下的地址，签过名的请求不发到别处` : '';
}

/* ----------------------------------------------------------- saved and typed */

const typed = new Map();           // key -> what the control holds, when it was touched
const wrong = new Map();           // key -> what is wrong with it
export const saving = { on: false, failed: null };       // failed: why nothing could be saved, when no field is to blame
let saved = {}, savedAt = 0;       // the newest configuration, from a GET or as the answer to a save

export function config() {
  const a = use('/api/config', null, { every: 60 });
  if (a.data && a.at > savedAt) { saved = a.data; savedAt = a.at; }
  return a;
}

const at = (o, key) => key.split('.').reduce((v, k) => v === null || v === undefined ? undefined : v[k], o);
const held = (f, v) => f.kind === 'number' ? String(v) : v;
const read = (f, v) => f.kind === 'number' ? (/^\d+$/.test(v.trim()) ? Number(v) : NaN) : f.kind === 'text' ? v.trim() : v;
const same = (f, a, b) => f.send ? JSON.stringify(f.send(a)) === JSON.stringify(f.send(b)) : Array.isArray(a) ? JSON.stringify(a) === JSON.stringify(b) : a === b;

export function savedValue(key) {
  const v = at(saved, key);
  return v === undefined ? FIELDS[key].dflt : v;
}
/** Whether the backend has a setting. An older one does not know the newest ones, and those are not shown then. */
const NEWEST = ['notify.digest', 'notify.job_reclaimed'];
export const there = (key) => !NEWEST.includes(key) || at(saved, key) !== undefined;
export const nameOf = (key) => { const { name } = FIELDS[key]; return typeof name === 'function' ? name() : name; };
export const value = (key) => typed.has(key) ? typed.get(key) : held(FIELDS[key], savedValue(key));
const changed = (key) => typed.has(key) && !same(FIELDS[key], read(FIELDS[key], typed.get(key)), savedValue(key));
const differs = (key) => !same(FIELDS[key], read(FIELDS[key], value(key)), FIELDS[key].dflt);
/** Whether somebody has set it: saved, and not the default. */
const chosen = (key) => !same(FIELDS[key], savedValue(key), FIELDS[key].dflt);

export function change(key, v) {
  typed.set(key, v);
  if (v === held(FIELDS[key], savedValue(key))) typed.delete(key);
  wrong.delete(key);
  saving.failed = null;
  invalidate();
}

/** The keys that are changed and not saved. */
export const unsaved = (keys = Object.keys(FIELDS)) => keys.filter(changed);
export const problem = (key) => wrong.get(key);

/** What can be said about a value without the backend, which looks at it again when it is saved. */
function flaw(key) {
  const f = FIELDS[key], v = read(f, value(key));
  if (f.kind === 'number') return v >= f.min && v <= f.max ? '' : `要填 ${num(f.min)} 到 ${num(f.max)} 之间的整数`;
  const plain = f.kind !== 'text' ? '' : !v && f.need ? f.need : f.re && !f.re.test(v) ? f.bad : v.length > f.max ? `最长 ${num(f.max)} 个字符` : '';
  return plain || (f.check ? f.check(v) : '');
}

function look(key) {
  const t = changed(key) && flaw(key);
  if (t) { wrong.set(key, t); invalidate(); }
}

/** Say at a setting what is wrong with it, and go there. */
/** What was said about a setting holds no longer. */
export const absolve = (key) => { if (wrong.delete(key)) invalidate(); };
export function fault(key, text) {
  wrong.set(key, text);
  after(toFault);
  invalidate();
}
const toFault = () => { const f = document.querySelector('[aria-invalid="true"]'); if (f) f.focus(); };

/* ---------------------------------------------------------------------- saving */

function patchOf(keys) {
  const out = {};
  for (const key of keys) {
    const f = FIELDS[key], v = read(f, value(key)), [head, tail] = key.split('.');
    if (tail) out[head] = Object.assign(out[head] || {}, { [tail]: v });
    else out[head] = f.send ? f.send(v) : v;
  }
  return out;
}

/** A message of the backend stands at the field whose name it begins with, and there it can do without that name, unless the
 * sentence goes on with it: “sco 的位置上没有…”. What is about no field stands in the bar. */
const ALONE = /^(必须|只能|要|最|不|在|含|“)/;
function blame(keys, message) {
  const [hit] = keys.flatMap((key) => [nameOf(key), key].filter((t) => message.startsWith(t)).map((t) => [key, t])).sort((a, b) => b[1].length - a[1].length), rest = hit && message.slice(hit[1].length).trim();
  if (hit) wrong.set(hit[0], FIELDS[hit[0]].kind !== 'own' && ALONE.test(rest) ? rest : message);
  else saving.failed = message;
}

async function send(keys) {
  const sent = keys.map((k) => [k, typed.get(k)]);
  try {
    saved = await post('/api/config', patchOf(keys));
    savedAt = Date.now();
    for (const [k, v] of sent) if (typed.get(k) === v) typed.delete(k);     // what was typed meanwhile stays
    return true;
  } catch (e) {
    blame(keys, e.message);
    return false;
  }
}

/* From the bar, which goes away when all is saved or given up, the focus returns to the field that was changed last. */
let last = null;
document.addEventListener('input', (e) => { if (e.target.closest('main')) last = e.target; }, { capture: true, passive: true });
function goBack(id = last && !last.isConnected ? last.id : null) {
  const field = id ? document.getElementById(id) : last;
  if (field && field.isConnected && (!document.activeElement || document.activeElement === document.body)) field.focus({ preventScroll: true });
}

/**
 * Save what is changed. Every group of keys is sent by itself, so that a mistake in one does not hold back the others.
 * Resolves to whether all of it was taken; if not, the first field with a mistake gets the focus, unless it is to `stay`.
 */
export async function save(groups, { stay = false } = {}) {
  if (saving.on) return false;
  saving.on = true;
  saving.failed = null;
  invalidate();
  let bad = 0, good = 0;
  for (const group of groups) {
    const keys = unsaved(group);
    // What the backend refused is asked again: the program may be there by now, the folder made.
    keys.forEach((k) => { wrong.delete(k); look(k); });
    if (keys.some((k) => wrong.has(k))) bad++;
    else if (keys.length && !saving.failed) { if (await send(keys)) good++; else bad++; }
  }
  saving.on = false;
  if (good) { loadSnapshot(); renew(); }
  const { id } = document.activeElement || {};
  after(() => { if (bad && !stay) toFault(); else if (id || keyed()) goBack(id); });   // a row that has moved, or a bar that is gone
  invalidate();
  return !bad;
}

export function discard() {
  if (keyed()) after(() => goBack());
  const kept = new Map(typed);
  typed.clear();
  wrong.clear();
  saving.failed = null;
  for (const id of Object.keys(pendingText)) pendingText[id] = '';
  toast('已放弃没保存的改动', { action: { text: '撤销', run: () => { for (const [k, v] of kept) typed.set(k, v); invalidate(); } } });
}

/** The quiet bar at the bottom, only there while something is not saved. */
export function saveBar() {
  const keys = unsaved();
  if (!keys.length && !saving.on) return null;
  return h('div', { key: 'savebar', class: 'set-save', role: 'group', 'aria-label': '没保存的改动' },
    saving.failed ? [icon('critical'), h('b', { role: 'alert' }, '没有保存'), h('span', { title: saving.failed }, saving.failed)]
      : [h('b', null, `有 ${keys.length} 项没保存`), h('span', null, listed(keys.map(nameOf), 3))],
    button('放弃', discard, { quiet: true, disabled: saving.on }), button(saving.on ? '正在保存' : '保存', null, { type: 'submit', main: true, disabled: saving.on }));
}

/* ------------------------------------------------------------------------ rows */

const idOf = (key) => 'set-' + key.replace(/\./g, '-');
/** The row an address has led to is lit for a moment. */
export const lit = local('form.lit', { at: null });
export const rowId = (at) => 'row-' + at.replace(/\./g, '-');
const rowOf = (at, cls, ...content) => h('div', { key: at, id: rowId(at), class: classes('set-row', cls, lit.at === at && 'is-lit') }, content);
const about = (key) => ({ 'aria-invalid': wrong.has(key) ? 'true' : null, 'aria-describedby': wrong.has(key) ? idOf(key) + '-bad' : null });

/** The arrow keys count up and down in a field for a number. */
function count(key) {
  const f = FIELDS[key], step = f.max >= 600 && f.min >= 15 ? 10 : 1;
  return (e) => {
    const way = { ArrowUp: 1, ArrowDown: -1 }[e.key], v = read(f, value(key));
    if (!way || Number.isNaN(v)) return;
    e.preventDefault();
    change(key, String(Math.min(f.max, Math.max(f.min, v + way * step))));
  };
}

const field = (key, o) => Object.assign({ id: idOf(key), type: 'text', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', value: value(key),
  oninput: (e) => change(key, e.target.value), onblur: () => look(key) }, about(key), o);

const CONTROL = {
  number: (key, f) => h('label', { class: 'set-field is-number' }, h('input', field(key, { inputmode: 'numeric', onkeydown: count(key) })), f.unit ? h('span', null, f.unit) : null),
  text: (key, f) => h('span', { class: classes('set-field', f.wide && 'is-wide') }, h('input', field(key, { placeholder: f.empty || (f.like ? '比如 ' + f.like : null) }))),
  choice: (key, f, known) => seg({ label: f.name, value: value(key), options: f.options.map(([v, text]) => [v, known && known[v] ? [text, h('small', null, known[v])] : text]), onChange: (v) => change(key, v) }),
  list: (key, f) => tokens({ id: idOf(key), label: f.name, list: value(key), split: f.split, hint: value(key).length ? '+' : '比如 ' + f.like, onList: (list) => { change(key, list); look(key); }, bad: about(key) }),
};

/** A long time in words beside its number: 1800 秒 is "30 分钟". */
function inWords(f, v) {
  const min = f.unit === '秒' ? v / 60 : f.unit === '分钟' ? v : 0;
  return v === 0 && f.off ? f.off : f.unit === '秒' && min >= 2 || min >= 120 ? spanMin(min) : null;
}

/** The way back to the default, where there is one that can be named. */
function back(key, f) {
  if (!f.dflt || f.kind === 'list' || f.kind === 'choice' || !differs(key)) return null;
  return h('button', { type: 'button', class: 'set-back', title: '改回默认', onclick: () => change(key, held(f, f.dflt)) }, f.kind === 'number' ? '默认 ' + f.dflt : '改回默认');
}

const noteOf = (key) => { const { note } = FIELDS[key]; return typeof note === 'function' ? note(value(key), savedValue(key)) : note; };

const named = (name, note) => [h('span', { class: 'set-name' }, name), note ? h('span', { class: 'set-note' }, note) : null];

/** One setting. All controls begin at one edge. A switch is one label from the name to the switch. `known`: what is known about
 * it, behind the control; for a choice what is known about each value, by the value. */
export function row(key, known) {
  const f = FIELDS[key], bad = wrong.get(key), text = named(nameOf(key), noteOf(key)), words = (t) => t ? h('span', { class: 'set-words' }, t) : null;
  return rowOf(key, classes('is-' + f.kind, bad && 'is-wrong', changed(key) && 'is-changed'),
    f.kind === 'switch' ? toggle({ label: [h('span', { class: 'set-text' }, text), words(known)], value: value(key), onChange: (on) => change(key, on) })
      : [h('label', { class: 'set-text', for: idOf(key) }, text),
        h('div', { class: 'set-end' }, CONTROL[f.kind](key, f, known), words(f.kind === 'choice' ? null : known || inWords(f, read(f, value(key)))), back(key, f))],
    bad ? h('p', { class: 'set-wrong', id: idOf(key) + '-bad', role: 'alert' }, icon('critical'), h('span', null, bad)) : null);
}

const LINES = new Map(SECTIONS.flatMap((s) => (s.lines || []).map(([at, name]) => [at, name])));
/** A line that is no setting of the backend: its name, what stands at the edge of the controls, and a sentence. */
export const line = (at, end, note) => rowOf(at, end ? null : 'is-plain', h('div', { class: 'set-text' }, named(LINES.get(at), note)), end ? h('div', { class: 'set-end' }, end) : null);

const folds = local('form.folds', {});

/** The rarely used settings behind one line, which names them. One that is not at its default stands before it, unless `all` are to stay behind. */
export function fold(id, keys, all) {
  const open = !!folds[id] || keys.some((k) => wrong.has(k)), first = (k) => !all && (chosen(k) || (!open && changed(k))), rest = keys.filter((k) => !first(k));
  return [keys.filter(first).map((k) => row(k)),
    rest.length ? h('button', { key: 'fold-' + id, type: 'button', class: 'set-fold', 'aria-expanded': String(open), onclick: () => folds.set({ [id]: !open }) },
      icon('right'), h('span', null, open ? '收起' : ['更多：', rest.map((k, i) => h('span', { key: k }, nameOf(k) + (i < rest.length - 1 ? '、' : '')))])) : null,
    open ? rest.map((k) => row(k)) : null];
}
/** Open the line behind which a row lies. */
export const unfold = (at) => { const home = SECTIONS.find((s) => (s.more || []).includes(at)); if (home) folds.set({ [home.id]: true }); };

/** Every section and row of 设置: {label, words, section, title: that of the section, at: the row, null for the section itself}. */
export function findable() {
  config();
  const said = (key) => { const { words, note } = FIELDS[key]; return [words, typeof note === 'string' ? note : ''].filter(Boolean).join(' '); };
  return SECTIONS.flatMap(({ id: section, title, words, keys = [], more = [], lines = [] }) => [{ label: title, words, section, title, at: null },
    ...[...keys, ...more].filter((k) => there(k) && nameOf(k) !== title).map((k) => ({ label: nameOf(k), words: said(k), section, title, at: k })),
    ...lines.map(([at, label, also]) => ({ label, words: also, section, title, at }))]);
}

/* ---------------------------------------------------------------------- tokens */

/** What stands in the field of a list of tokens and is not one yet, by the id of the field. */
export const pendingText = local('form.tokens', {});

/**
 * A list of short texts as small tiles that can be taken away, and a field for the next one, which becomes a tile with Enter,
 * a separator (split), or when the field is left. `before`: words that stand in front of the first one.
 */
export function tokens({ id, label, before, list, split, onList, hint, bad }) {
  const typing = pendingText[id] || '';
  const focus = () => after(() => { const f = document.getElementById(id); if (f) f.focus(); });
  const add = (raw) => {
    const more = raw.split(split).map((t) => t.trim()).filter((t, i, all) => t && !list.includes(t) && all.indexOf(t) === i);
    pendingText.set({ [id]: '' });
    if (more.length) onList(list.concat(more));
  };
  return h('div', { class: 'set-tokens', onclick: (e) => { if (e.target === e.currentTarget) e.currentTarget.lastElementChild.focus(); } },
    before ? h('span', { key: 'before', class: 'set-before' }, before) : null, list.map((t) => h('span', { key: t, class: 'set-token' }, t,
      h('button', { type: 'button', 'aria-label': '去掉 ' + t, onclick: () => { onList(list.filter((x) => x !== t)); focus(); } }, icon('close')))),
    h('input', Object.assign({ key: 'next', id, type: 'text', 'aria-label': label, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', value: typing, placeholder: hint,
      oninput: (e) => { const v = e.target.value; if (split.test(v) && !e.isComposing) add(v); else pendingText.set({ [id]: v }); },
      onkeydown: (e) => {
        if (e.key === 'Enter' && typing.trim() && !composing(e)) { e.preventDefault(); add(typing); }
        if (e.key === 'Backspace' && !typing && list.length) { e.preventDefault(); onList(list.slice(0, -1)); }
      },
      onblur: () => { if (typing.trim()) add(typing); } }, bad)));
}

/* -------------------------------------------------------------- the self-check */

export const checked = local('form.check', { list: null, at: null, busy: false, error: null });
/** How many jobs run or wait in the whole workspace: the list has only mine while the other members are not shown. */
export const jobsNow = ({ jobs, summary: { ws } }) => Math.max(jobs.length, ws.running_jobs + ws.queued_jobs);

/** Ask the backend to go through its surroundings; it reads the saved configuration and takes some seconds. */
export async function runCheck() {
  if (checked.busy) return;
  checked.set({ busy: true, error: null });
  try { checked.set({ list: (await api('/api/doctor')).checks, at: now() }); } catch (e) { checked.set({ error: e.message }); }
  checked.set({ busy: false });
}

const WINDOWS = /Win/.test(navigator.platform || '');
/** A line for the terminal that calls sco: where its installer puts it, or where it was found. */
function sco(what) {
  const at = (checked.list || []).find((c) => c.name === '找到 sco' && c.ok), odd = at && !/[\\/]\.sco[\\/]bin[\\/]/.test(at.detail) ? at.detail : null;
  return scoLine(what, odd);
}
const FROM = 'https://sco.sensecore.cn/registry/install.' + (WINDOWS ? 'ps1' : 'sh');
/** How sco gets onto this computer: [what the line does, the line]. */
export const INSTALL = [['下载官方的安装脚本', (WINDOWS ? 'curl.exe' : 'curl') + ' -O ' + FROM], ['看过内容，再运行它', WINDOWS ? 'powershell -ExecutionPolicy Bypass -File .\\install.ps1' : 'sh install.sh']];
export const signIn = () => sco('init');

/** What a result says: "timeout：…" is "超时：…". How to sign in is left to the remedy, which has the line to copy. */
export const detailOf = (c) => (c.text || c.detail).replace(/^(\w+)：/, (m, kind) => kindOf(kind, c.detail) ? kindOf(kind, c.detail) + '：' : m).replace(/。在终端里运行 sco init.*$/, '');

/** What to do about a result that is not good: {text, commands: lines for a terminal, at: the section of 设置 to go to}, each if there is any. */
export function remedy(c) {
  if (c.ok) return null;
  if (c.name === '找到 sco') return { text: '下载官方的安装脚本，看过内容再运行。装在别处时，填上它的位置', commands: INSTALL.map(([, line]) => line), at: 'connection' };
  if (/^auth：/.test(c.detail) && isBarred('auth', c.detail)) return !c.name || c.name === '工作空间可列任务' ? { text: '核对工作空间的名字。没错的话，要请学院给这个账号开通', at: 'connection' } : c.name === '能看到我的账号' ? null : { text: '要用的话，请学院给这个账号开通' };
  if (/^auth：/.test(c.detail)) return { text: '在终端里登录，AccessKey 只输在那里', commands: [signIn()] };
  if (c.name === 'AFS 可读' && /^(server|not_found)：/.test(c.detail)) return { text: 'sco 的 AFS 组件要单独装一次。装过的话，核对一下卷和目录', commands: [sco('components install afs')], at: 'connection' };
  if (/^not_found：/.test(c.detail) || c.name === '工作空间') return { text: '核对工作空间的名字，和控制台里的一样', at: 'connection' };
  if (/^(timeout|server|rate_limited)：/.test(c.detail)) return { text: '过几分钟再试' };
  if (c.name === '能看到我的账号') return { text: '新账号不用管，交过任务就会通过。也核对一下账号有没有拼错', at: 'connection' };
  if (c.name === 'AFS 可读' && /目录配额/.test(c.detail)) return { text: '卷里没有这个目录的配额，核对一下 AFS 目录', at: 'connection' };
  if (c.name === 'AFS 可读') return { text: '有任务挂过 AFS 以后会自己认出来，也可以把卷和目录填上', at: 'connection' };
  if (/^AOSS/.test(c.name)) return /“设置 → 对象存储”|还没有填|aoss-key/.test(c.detail) ? { at: 'store' } : null;      // it says itself what to do
  if (c.name === '数据目录可写') return { text: '历史和设置都存在那里。改一下目录的权限，再查一次' };
  return null;
}

/** The same for a source of the snapshot that does not answer. */
export const cureOf = ({ error_kind: kind, error }) => remedy({ name: kind === 'not_installed' ? '找到 sco' : '', detail: `${kind}：${error}` }) || {};

/** A line for a terminal: a button that copies it. A long one is broken after a slash. */
export const command = (line) => h('button', { type: 'button', class: 'set-cmd', title: '复制', onclick: () => copyText(line, '已复制，粘到终端里执行') },
  h('code', null, line.split('/').map((t, i, all) => i < all.length - 1 ? [t + '/', h('wbr')] : t)), icon('copy'));
