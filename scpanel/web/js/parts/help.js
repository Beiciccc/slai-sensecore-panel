/* What the marks mean, first those of the page one looks at; what the words of the panel mean; and the keyboard shortcuts. The marks are drawn with
 * the styles of the charts themselves, and the list of shortcuts is made from what is bound, so neither can be out of date. */

import { classes, h } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { keyText, shortcuts } from '../core/keys.js';
import { pref, setPref } from '../core/prefs.js';
import { route } from '../core/router.js';
import { isDark } from '../core/theme.js';
import { GONE } from '../charts/tile.js';
import { TAKEN, WORKED } from './bits.js';
import { button, seg } from './controls.js';
import { icon } from './icons.js';

const st = local('help', { open: false, part: 'marks', word: null });
let back = null;

/** Shows or hides the sheet; `part` opens it at 'marks', 'words' or 'keys', `word` points at one of the words, or by its id at one of the marks. */
export function toggleHelp(open = !st.open, part = st.part, word = null) {
  if (open === st.open && !(open && word)) return false;
  if (open && !st.open) back = document.activeElement;
  st.set({ open, part, word });
  after(() => { const el = open ? document.getElementById('help') : back; if (el && el.isConnected && el.focus) el.focus({ preventScroll: true }); const row = open && word && el ? el.querySelector('.is-asked') : null; if (row) row.scrollIntoView({ block: 'nearest' }); });
  return true;
}

/* The sheet covers the page, so Tab goes round in it. */
function round(e) {
  if (e.key !== 'Tab') return;
  const all = [...e.currentTarget.querySelectorAll('button, a[href], input, [tabindex="0"]')].filter((x) => !x.disabled && x.tabIndex >= 0), on = document.activeElement, end = e.shiftKey ? all[0] : all[all.length - 1];
  if (!all.length || (on !== end && !(e.shiftKey && on === e.currentTarget))) return;
  e.preventDefault();
  (e.shiftKey ? all[all.length - 1] : all[0]).focus();
}

const cell = (cls, style, ...kids) => h('i', { class: 'tile is-tiny ' + (cls || ''), style }, kids), cells = (ramp) => [1, 2, 3, 4].map((i) => cell('', { '--b': `var(--${ramp}${i})` }));
const line = (kind) => h('i', { class: 'mk-line is-' + kind }), flag = (...text) => h('i', { class: 'mk-flag' }, text), mood = (name, tone) => icon(name, 'mk-mood ' + tone), ends = (...list) => list.map((k) => h('i', { class: 'e-key is-' + k }));
const lost = () => h('i', { class: 'hole is-lost' }, h('svg', { class: 'ic', viewBox: '0 0 18 18' }, h('path', { d: GONE, class: 'f' })));

/* id: [its name, how it looks, what it means] */
const MARKS = {
  work: () => ['在算', cells('u'), `在算，越${isDark() ? '亮' : '深'}越忙`],
  idle: () => ['空着', cell('is-off', null, icon('ring')), '空着，什么都没加载'],
  stall: () => ['占着显存', cell('is-off', null, icon('halt')), '占着显存，但没在算'],
  fresh: () => ['刚开跑', cell('is-off is-new', null, icon('fresh')), '刚开跑，还没开始算'],
  none: () => ['还没采样', cell('is-none'), '还没采样，或者没读到'],
  serving: () => ['在替别的项目跑', cell('is-marked', { '--b': 'var(--u3)', '--m': 'var(--p1)' }), '右上角有小方块：在替那个项目跑任务'],
  gone: () => ['刚被收回', lost(), '被收回的，画在它原来的位置'],
  asked: () => ['在排队的请求', h('i', { class: 'hole', style: { '--c': 'var(--p0)' } }), '在排队的请求，颜色是项目'],
  others: () => ['别人的卡', [1, 2, 3].map((i) => cell('', { key: i, '--b': 'var(--strip)' })), '别人的卡，看不到忙不忙'],
  silver: () => ['银色', cells('m'), `不是利用率的量，越${isDark() ? '亮' : '深'}越多`],
  run: () => ['在跑的线', line('running'), '在跑'],
  done: () => ['灰的线', line('done'), '跑完了，或者停掉了'],
  taken: () => ['红的尽头', line('taken'), '被收回，或者程序自己退出，平台不说是哪一种'],
  failed: () => [isDark() ? '白的尽头' : '黑的尽头', line('failed'), '失败'],
  queued: () => ['空心的线', line('queued'), '在排队'],
  soon: () => ['空心方块', h('i', { class: 'mk-soon' }), '约什么时候开跑：一半可能在方块以前，八成可能在线的尽头以前'],
  hatch: () => ['斜线', h('i', { class: 'mk-hatch' }), '还没发生，是预计'],
  flag: () => ['旗子', flag(h('b', null, 'A −31')), '回收潮：集群 A 几分钟里收回了我的 31 张，点开看名单'],
  both: () => ['两个数的旗子', flag(h('b', null, '−63'), ' 我 −19'), '回收潮：一共收回 63 张，其中我的 19 张'],
  stroke: () => ['短红线', h('i', { class: 'mk-stroke' }), '没标数字的回收潮，越长收得越多'],
  wait: () => ['等多久开跑', h('i', { class: 'mk-wait' }), '等多久开跑：一半的请求在框的尽头以前，八成在线的尽头以前'],
  used: () => ['用上和没用上', [cell('', { key: 'a', '--b': 'var(--u3)' }), cell('', { key: 'b', '--b': 'var(--m1)' })], '玫红的是用上的卡时，灰的是没用上的'],
  afs: () => ['AFS 的一格', [cell('', { key: 'a', '--b': 'var(--m4)' }), cell('', { key: 'b', '--b': 'var(--m2)' }), cell('is-none', { key: 'c' })], `一格 10 GB：最${isDark() ? '亮' : '深'}的是近 7 天写进的，空着的格子里写着哪天会写到那里`],
  days: () => ['容器的一格', [h('i', { key: 'a', class: 'mk-day' }), h('i', { key: 'b', class: 'mk-day' }), h('i', { key: 'c', class: 'mk-day is-thin' })], '一格是一天，从创建到现在。细线是没有卡的容器'],
  easy: () => ['好抢', mood('tick', 'good'), '好抢：比平时等得短，或者十分钟内就开跑'],
  normal: () => ['正常', mood('level', ''), '正常：和平时差不多'],
  hard: () => ['难抢', mood('warning', 'warn'), '难抢：比平时久得多'],
  storm: () => ['正在回收', mood('wave', 'crit'), '正在回收：几分钟里已经收回一批卡'],
  unsure: () => ['说不准', h('b', null, '说不准'), '说不准：近 3 小时没人开跑，或者记录太少'],
  ended: () => ['开跑和结束', ends('start', 'done', 'stopped'), '开跑，跑完，停掉'],
  losses: () => ['被收回和失败', ends('taken', 'failed'), '被收回，失败'],
  crowd: () => ['画不下的', h('b', null, '+13'), '这一截画不下的，还有 13 张'],
  tide: () => ['事件里的回收潮', h('span', null, 'B\u2002', h('b', null, '−14')), '回收潮：集群 B 收回了我的 14 张，后面小字是它一共收了几张'],
};
const GROUPS = [
  ['一格是一张卡', ['work', 'idle', 'stall', 'fresh', 'none', 'serving', 'gone', 'asked', 'others', 'silver']],
  ['别的格子', ['used', 'afs', 'days']],
  ['一条线是一张卡的一次运行', ['run', 'done', 'taken', 'failed', 'queued', 'soon', 'hatch']],
  ['回收潮', ['flag', 'both', 'stroke']],
  ['集群现在怎么样', ['easy', 'normal', 'hard', 'storm', 'unsure', 'wait']],
  ['事件页的一行是一小时，上半截开跑，下半截结束，一格一张卡', ['ended', 'losses', 'tide', 'crowd']],
];
const CARDS = ['work', 'idle', 'stall', 'fresh', 'none', 'serving'], MOODS = ['easy', 'normal', 'hard', 'storm', 'unsure'], LINES = ['run', 'done', 'taken', 'failed', 'queued'];
/* What stands on a page, in the order in which one meets it there. */
const ON = {
  overview: [...CARDS, 'gone', 'asked', ...MOODS, 'hatch', 'flag', 'stroke'], wall: [...CARDS, 'gone'], timeline: [...LINES, 'soon', 'hatch', 'flag', 'stroke'], usage: ['used', 'silver', 'flag', 'stroke'], jobs: [...LINES, 'hatch', 'flag', 'stroke'], pool: [...CARDS, 'asked', 'hatch'],
  storage: ['afs'], cci: ['days'],
  clusters: [...MOODS, 'wait', 'work', 'idle', 'stall', 'fresh', 'none', 'others', 'asked', 'both', 'stroke'], spot: [...MOODS, 'silver', 'gone', 'hatch', 'flag', 'stroke'], replay: ['gone', 'asked', 'others', 'storm', 'flag', 'stroke'], members: ['both', 'stroke', 'queued'], events: ['ended', 'losses', 'tide', 'crowd', 'flag', 'stroke'],
};
/** What one has to know to read any page, each with its mark, in one line; above 总览 until one says that one knows. */
export function hello() {
  if (pref('hello', 0)) return null;
  const said = { work: `玫红的是在算的卡，越${isDark() ? '亮' : '深'}越忙`, idle: (isDark() ? '暗' : '灰') + '的没在算', asked: '空心的在排队', flag: '小旗是回收潮：平台一次收回一批闲时卡' };
  return h('div', { key: 'hello', class: 'strip-note is-hello', role: 'note', 'aria-label': '怎么看' },
    h('ul', null, Object.keys(said).map((id) => h('li', { key: id }, id === 'flag' ? flag() : MARKS[id]()[1], said[id]))),
    button('全部记号', () => toggleHelp(true, 'marks'), { quiet: true, class: 'is-small' }), button('知道了', () => setPref('hello', 1), { class: 'is-small' }));
}

/** For the search: [[id, name, meaning]]. */
export const marks = () => Object.keys(MARKS).map((id) => { const [name, , text] = MARKS[id](); return [id, name, text]; });

/** What the words mean that are not said on the pages: [word, meaning, what else one may type to find it]. */
export const WORDS = [
  ['交任务', '在平台网页上交，或者用 sco 交。这个面板只看不改', '提交 怎么交 怎么交任务 提交任务 怎么提交 怎么提交任务 tijiao jiaorenwu submit'],
  ['现在要等，平时等，一般等', '一半的请求在这段时间里开跑，另一半更久。现在要等按近 3 小时算，平时等和一般等按近 3 天算', '要等多久 等多久 等待 排队时间 yaodengduojiu dengdai'],
  ['闲时', '不占名额，但平台随时可能收回', 'xianshi spot'],
  ['标准', '不会被收回，每人名额固定', 'biaozhun reserved 标准卡'],
  ['调试', '另一个小集群，跑短的试验，每次有时限', 'tiaoshi debug'],
  ['回收潮', '平台在几分钟里收回一批闲时卡，常常一次十几张。图上是小旗子', 'huishouchao hsc 回收 收回'],
  ['被收回', TAKEN + '。平台不会自己再交；存了检查点的，再交一次可以接着跑', 'beishouhui shouhui 抢占 preempted'],
  ['检查点', '训练中途存下的进度，被收回以后从那里接着跑', 'jianchadian checkpoint 续跑 断点'],
  ['反复被收回', '同一个任务名至少被收回三次，而且占结束了的三分之二以上'],
  ['停掉', '自己或者调度器停的，不是失败', 'tingdiao stopped'],
  ['启动中，恢复中', '启动中：卡已经分到，容器还没起来。恢复中：平台正在把任务重新拉起来', 'qidong huifu starting recovering'],
  ['利用率', '显卡在算的时间占多少，就是 nvidia-smi 里的 GPU-Util。平均利用率是所有在用的卡的平均', 'liyonglv util 平均利用率'],
  ['没在算', '空着和占着显存的都算：利用率一直低于 5%，刚开跑的 15 分钟不算', 'meizaisuan idle 空着 占着显存 闲着'],
  ['采样', '每隔几分钟进自己的任务里读一次 nvidia-smi，不影响任务', 'caiyang'],
  ['一半可能', '差不多的请求里，一半在那之前就开跑了。八成可能也是这样算的'],
  ['好抢，正常，难抢', '近 3 小时要等多久，和这个集群自己的平时比', 'haoqiang nanqiang zhengchang'],
  ['说不准', '记录太少，或者近 3 小时没人开跑，就不硬猜', 'shuobuzhun'],
  ['卡时', '1 张卡用 1 小时是 1 卡时', 'kashi'],
  ['用上，没用上', WORKED, 'yongshang 有效'],
  ['24 小时里能跑', '交出去的 24 小时里，扣掉排队和被收回，平均能跑多久'],
  ['没被收回的', '开跑这么久以后，还没被平台收回的占多少。自己跑完的不算'],
  ['一半跑满', '一直跑下去的话，有一半的可能到这时还没被收回。自己跑完的不算'],
  ['一般跑', '同一个任务名每次跑多久，一半比这久，怎么结束的都算'],
  ['有卡的时间', '这段时间里，这个任务名至少有一个在跑的部分'],
  ['有卡', '至少拿到过一张卡，在跑的时间'],
  ['调度器', '在自己电脑上自动交任务、补任务的程序，卡池页读它们写的文件'],
  ['卡池，借出', '几个项目的调度器把卡放在一起用，手里没活的卡先借给别的项目'],
  ['节点', '任务的一个容器，占一台机器或者它的一部分。多数任务只有一个', 'jiedian worker node'],
  ['工作空间', '大家一起用卡的地方，任务都交在里面', 'gongzuokongjian workspace'],
  ['sco', '平台的命令行工具，面板用它来查', 'cli 命令行'],
  ['MIG', '一张卡切成几份，按份数算，不算进卡数'],
  ['CCI', '写代码和调试用的容器，占了卡就一直占着，挂起才放开'],
  ['AFS', '大家共用的硬盘，任务直接读写，每人有上限。写满以后什么都写不进去，在跑的任务会失败'],
  ['对象存储', '按文件存取，容量大，适合放不常用的', 'aoss s3 桶'],
  ['小窗', '点菜单栏或托盘的图标打开的那一小块，只有最要紧的几行', 'xiaochuang tray 菜单栏'],
];

const ORDER = ['到处可用', '去哪一页'], place = (group) => { const i = ORDER.indexOf(group); return i < 0 ? ORDER.length : i; };
const keys = (k) => (k === ' ' ? [k] : k.split(' ')).map((one, i) => [i ? h('span', { class: 'then' }, '再按') : null, h('kbd', null, keyText(one))]);

const list = (group, rows) => h('section', { key: group }, h('h3', null, group), h('dl', null, rows));
/* The marks of the page first; the rest of each kind below them, so that no mark stands there twice. */
function marksPart() {
  const own = ON[route.page] || [], row = (id) => { const [, mark, text] = MARKS[id](); return h('div', { key: id, class: st.word === id ? 'is-asked' : null }, h('dt', null, mark), h('dd', null, text)); };
  return [own.length ? h('section', { key: 'here', class: 'is-here' }, h('h3', null, '这一页'), h('dl', null, own.map(row))) : null,
    GROUPS.map(([group, ids]) => { const more = ids.filter((id) => !own.includes(id)); return more.length ? list(own.length && more.length < ids.length ? '其他：' + group : group, more.map(row)) : null; })];
}
const PARTS = [
  ['marks', '记号', marksPart],
  ['words', '名词', () => h('dl', null, WORDS.map(([word, text]) => h('div', { key: word, class: st.word === word ? 'is-asked' : null }, h('dt', null, word), h('dd', null, text))))],
  ['keys', '快捷键', () => shortcuts().sort((a, b) => place(a[0]) - place(b[0])).map(([group, all]) => list(group, all.map((b) =>
    h('div', { key: b.text }, h('dt', null, b.text), h('dd', null, b.keys.map((k, i) => [i ? h('span', { class: 'then' }, '或') : null, keys(k)]))))))],
];

/* All parts lie on top of each other, so the sheet keeps its size when another one is chosen. */
export function help() {
  if (!st.open) return null;
  return h('div', { key: 'help', class: 'scrim', onclick: (e) => { if (e.target === e.currentTarget) toggleHelp(false); } },
    h('div', { id: 'help', class: 'sheet help', role: 'dialog', 'aria-modal': 'true', 'aria-label': '记号、名词和快捷键', tabindex: '-1', onkeydown: round },
      h('header', null, seg({ label: '看什么', value: st.part, options: PARTS.map(([id, text]) => [id, text]), onChange: (part) => st.set({ part }) }),
        h('button', { type: 'button', class: 'icon-btn', 'aria-label': '关闭', onclick: () => toggleHelp(false) }, icon('close'))),
      h('div', { class: 'help-parts' }, PARTS.map(([id, , content]) => h('div', { key: id, class: classes('help-' + id, id !== st.part && 'is-off'), 'aria-hidden': id === st.part ? null : 'true' }, content())))));
}
