/* 开始使用: the page as long as there is no workspace. At the left what is to be done, headed by how far it is: every step says
 * where to find what it asks for, and once the platform has answered, how that shows. At the right the place of my cards, still
 * empty, and under it a line for everything the panel asks for: how often, with which command, and then what came back. With the
 * first round the cards are filled in, and once they have been read they light up. From there it goes on to 总览, where the
 * same cards take their places. */

import { h, classes } from '../core/dom.js';
import { after, invalidate, local } from '../core/app.js';
import { byWork, cards, SIGNS, STATES } from '../core/cards.js';
import { loadSnapshot, renew, state } from '../core/data.js';
import { bytesParts, isNum, now, num, spanMin, stamp, sum } from '../core/format.js';
import { clusterShort } from '../core/names.js';
import { waiting } from '../core/queue.js';
import { refresh, refreshing } from '../core/refresh.js';
import { go, route } from '../core/router.js';
import { isRunning, keyOf, tailOf, titleOf } from '../core/runs.js';
import { backfill, fetched, isBarred, kindOf } from '../core/status.js';
import { animate } from '../charts/core.js';
import { rememberCards } from '../charts/flight.js';
import { Wall } from '../charts/wall.js';
import { levelIcon, pending, rampKey, SUBMIT, swatch } from '../parts/bits.js';
import { cardTip, requestTip } from '../parts/cards.js';
import { button } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { absolve, checked, command, config, cureOf, detailOf, fault, fold, INSTALL, jobsNow, problem, remedy, row, runCheck, save, savedValue, saving, signIn, unsaved, value } from '../parts/form.js';
import { icon } from '../parts/icons.js';
import { sockets } from '../parts/sockets.js';

const SCO = ['sco_path', 'profile'];
const KEYS = ['workspace', 'user_name', 'reserved_quota_gpus', 'afs_volume_id', 'afs_dir'];
/* sent: when the workspace was saved, and with that the first round asked for; from: the page in the address then;
 * full, lit: how many of the cards are filled in, and how many of them have their light. */
const st = local('setup', { sent: 0, from: '', full: 0, lit: 0 });

export function view() {
  const a = config();
  if (!a.data) return [h('section', { key: 'none', class: 'panel start-steps' }, a.error ? pending(a, 0, () => renew('/api/config')) : h('h2', { class: 'start-late' }, '正在读设置')), chip(mine())];
  if (!checked.list && !checked.busy && !checked.error) after(runCheck);
  if (!met) after(greet);
  if (st.sent && route.page !== st.from) after(leave);             // another page was chosen meanwhile
  return [steps(), chip(mine())];
}

/** What stands in the place of a page that has nothing to show before the first round: the plate at the right by itself, with what
 * has come by now, or in the place of the cards what is in the way. */
export function first() {
  config();
  const bad = trouble();
  if (bad) { waited = 0; return chip(halted(bad), true); }
  waited = waited || now();
  clearTimeout(clock);
  clock = setTimeout(invalidate, 15e3);                             // the snapshot stays the same while nothing comes
  return chip(sockets('我的卡', long(waited) || { note: ahead() }), true);
}
let waited = 0, clock = 0;                         // since when first() stands there without an answer

/** What is said when the first round takes more than a minute. */
const long = (since) => now() - since < 60 ? null : { note: `已经等了 ${spanMin((now() - since) / 60)}，通常十几秒`, action: { text: '去自检', run: () => go('settings', { section: 'check' }) } };

let met = false;
/** The first field is ready for typing. Who comes back from the terminal, where sco was put in, finds it found. */
function greet() {
  met = true;
  const f = document.getElementById('set-workspace');
  if (f && !f.value && document.activeElement === document.body) f.focus({ preventScroll: true });
  window.addEventListener('focus', () => { const sco = found('找到 sco'); if (sco && !sco.ok && document.querySelector('.start-steps')) runCheck(); });
}

/* ------------------------------------------------------------- from here to 总览 */

/* The frame leaves this page as soon as the backend knows a workspace. The first round is worth watching, so that is held
 * back until the person goes on. */
function hold(on) {
  Object.defineProperty(state, 'setup', on ? { configurable: true, enumerable: true, get: () => true, set() {} }
    : { configurable: true, enumerable: true, writable: true, value: !savedValue('workspace') });
  window[on ? 'addEventListener' : 'removeEventListener']('click', onward);
}

/** The page in the address is the one that waits behind this, so a link to it, which would change nothing, leads there all the same. */
const onward = (e) => { const a = e.target instanceof Element && e.target.closest('.side a:not([aria-current])'); if (a && a.getAttribute('href') === '#' + route.page && arrived()) enter(route.page); };

function leave() {
  rememberCards();
  hold(false);
  st.set({ sent: 0, full: 0, lit: 0 });
}
/** On to a page, the cards with it. */
const enter = (page) => { leave(); go(page); };

/** Whether the backend knows what to ask for, whether its first answer about the jobs is there, or else what is in the way. */
const known = () => !state.snap.setup_required;
const arrived = () => known() && fetched('jobs_active');
function trouble() {
  const s = known() ? state.snap.sources.jobs_active : null;
  return s && s.ok === false && !arrived() ? s : null;
}

/** Look every second until the first round, the history and the readings are there. */
async function watch() {
  for (let read = null, ready = false; st.sent;) {
    const b = backfill(), g = state.snap.gpu, newest = g.summary ? g.summary.newest_at : null;
    if (newest !== read) { read = newest; renew('/api/gpu/matrix'); }
    if (arrived() && !ready) { ready = true; after(offer); }
    if (arrived() && b && (b.done || b.error) && (g.reason || read)) return;
    await new Promise((r) => setTimeout(r, 1000));
    await loadSnapshot();
    if (!arrived()) invalidate();                                   // the seconds count on
  }
}

/** The button that was pressed was off meanwhile and has lost the focus: it gets it back, now as the way on. */
function offer() {
  const go = document.querySelector('.start-steps footer .btn');
  if (go && document.activeElement === document.body) go.focus({ preventScroll: true });
}

async function submit(e) {
  e.preventDefault();
  await looking;
  const changed = unsaved([...SCO, ...KEYS]).length;
  if (!changed && arrived()) { enter('overview'); return; }
  if (!changed && trouble()) { refresh(); return; }
  if (!value('workspace').trim()) { fault('workspace', '要填工作空间'); return; }
  hold(true);
  const ok = await save([SCO, KEYS]);
  if (!ok) { hold(st.sent > 0); return; }
  const first = !st.sent;
  st.set({ sent: now(), from: route.page, full: 0, lit: 0 });
  runCheck();
  if (first) watch();
}

/* -------------------------------------------------------------- the three steps */

/** state: 'done', 'bad', or nothing for a step that is still to be done. */
const step = (n, state, ...content) => h('li', { key: n, class: state ? 'is-' + state : 'is-open' }, h('span', { class: 'start-n num' }, state === 'done' ? icon('tick') : state === 'bad' ? levelIcon('critical') : n), h('div', null, content));
const found = (name) => (checked.list || []).find((c) => c.name === name);
const mistake = (text) => h('p', { class: 'set-wrong', role: 'alert' }, icon('critical'), h('span', null, text));

/** How far it is, in a word or two. */
function headline({ missing, out, barred, bad, kind, touched }) {
  if (missing) return '先装 sco';
  if (out) return 'sco 没有登录';
  if (barred && !touched) return '看不到工作空间';
  if (kind === 'not_found' || problem('workspace')) return '工作空间不对';
  if (bad) return '没接上';
  if (st.sent && !touched) return arrived() ? '接上了' : '正在取数据';
  return value('workspace').trim() ? '可以开始了' : '还差工作空间';
}

let told = 0;                                      // of which start it has been said what is wrong with the workspace

function steps() {
  const bad = trouble(), kind = bad && bad.error_kind, sco = found('找到 sco'), missing = !!sco && !sco.ok, barred = !!bad && isBarred(kind, bad.error), out = kind === 'auth' && !missing && !barred, touched = unsaved([...SCO, ...KEYS]).length > 0;
  const there = arrived() && !touched, me = there && savedValue('user_name');
  const wrong = (kind === 'not_found' || barred) && !touched, named = `“${savedValue('workspace')}”`;
  if (wrong && told !== st.sent) { told = st.sent; after(() => fault('workspace', barred ? `平台不让这个账号看${named}。名字没错的话，要请学院开通` : `平台上没有${named}，核对一下名字`)); }
  // The platform has answered since, or it fails for another reason.
  if (!wrong && told && (there || bad) && !touched && problem('workspace')) { told = 0; after(() => absolve('workspace')); }
  const more = ['reserved_quota_gpus', 'afs_volume_id', 'afs_dir', 'sco_path', 'profile'];
  return h('form', { key: 'steps', class: 'panel start-steps', novalidate: true, onsubmit: submit },
    h('h2', { role: 'status' }, headline({ missing, out, barred, bad, kind, touched })),
    h('ol', null,
      step(1, missing || out || checked.error ? 'bad' : sco ? 'done' : '', h('div', { onfocusout: look }, scoStep(sco, out && bad, there || (wrong && !barred), st.sent && !touched))),
      // Without sco nothing further can be done, so the other steps wait.
      missing ? [step(2, 'later', h('h3', null, '工作空间')), step(3, 'later', h('h3', null, '账号'))]
        : [step(2, there ? 'done' : wrong || problem('workspace') ? 'bad' : '', row('workspace', there ? '读到了' : null)),
          step(3, me ? 'done' : '', row('user_name', !me ? null : counted(state.snap).mine ? '找到了' : '还没有这个账号的任务，新账号正常'))]),
    missing ? null : h('div', { key: 'more', class: 'start-more', onfocusout: look }, fold('setup', more, true)),
    h('p', { key: 'promise', class: 'start-promise' }, [h('b', null, '只看不动。'), '经本机的 sco 查任务、显卡和存储，', '不交任务，也不停任务。', '查到的只存在这台电脑上'].map((part, i) => h('span', { key: i }, part))),
    missing ? null : foot(bad, there));
}

let looking = null;
/** Another sco is looked for right away, not only when everything is saved. */
function look() {
  if (looking || !unsaved(SCO).length) return;
  looking = save([SCO], { stay: true }).then((ok) => { looking = null; if (ok) runCheck(); });
}

/* A path that was refused may be right by now: it is sent again, and the check follows. */
const again = (text) => button(checked.busy ? '正在找' : text, () => { look(); if (!looking) runCheck(); }, { disabled: checked.busy });

/** The first step does itself, unless sco is missing, or there but not signed in (`out`: why). Whether it is signed in shows
 * with the first answer (`there`); until something was asked for (`sent`) it can only be reminded of. */
function scoStep(sco, out, there, sent) {
  const version = found('sco 版本'), says = (title, note, ...more) => [h('h3', null, title), note ? h('p', { class: 'start-note' }, note) : null, more], line = (text, run) => h('div', { key: text, class: 'start-line' }, h('p', null, text), command(run));
  if (out) return says('在终端里登录', out.error, line('AccessKey 在平台控制台里建，只输在终端里', signIn()));
  if (checked.error) return says('没有查成', checked.error, again('再查一次'));
  if (!sco) return says('sco', '正在这台电脑上找');
  if (!sco.ok) return says('没有找到 sco', '大装置官方的命令行，面板靠它问平台。在终端里做三件事', INSTALL.map(([text, run]) => line(text, run)), line('登录。AccessKey 在平台控制台里建，只输在终端里', signIn()), row('sco_path'), again('再找一次'));
  return says(version && version.ok ? 'sco ' + version.detail : 'sco', sco.detail + (there ? '，已登录' : ''), version && !version.ok ? mistake('没有问到版本，' + detailOf(version)) : null,
    there || sent ? null : line('没登录过的话，先在终端里登录。AccessKey 在平台控制台里建，只输在终端里', signIn()));
}

/** The way on, above it what is in the way of that, and beside it what else is good to know. */
function foot(bad, there) {
  const changed = unsaved([...SCO, ...KEYS]).length > 0, waits = st.sent && !changed && !arrived() && !bad, data = found('数据目录可写');
  const text = saving.on ? '正在保存' : !st.sent || changed ? '开始' : refreshing.on ? '正在再试' : bad ? '再试一次' : '进入总览';
  const late = there ? ASKED.filter((a) => ['past', 'gpu'].includes(a.id) && comes(a)).map((a) => a.name) : [];
  return h('footer', { key: 'foot' },
    saving.failed ? mistake('没有保存：' + saving.failed) : data && !data.ok ? mistake(`数据目录不能写：${data.detail}。${remedy(data).text}`)
      : bad && !['auth', 'not_found', 'not_installed'].includes(bad.error_kind) ? mistake([`${kindOf(bad.error_kind, bad.error) || '出错'}：${bad.error}`, cureOf(bad).text].filter(Boolean).join('。')) : null,
    button(text, null, { type: 'submit', main: true, disabled: saving.on || waits || refreshing.on }),
    there ? h('p', null, late.length ? late.join('和') + '在后台接着取，不用等' : '以后打开就直接到总览') : !st.sent ? h('p', null, '点了开始，左边的页面才有内容') : null);
}

/* ------------------------------------------------------- the place of my cards */

const whose = () => !!savedValue('user_name') || state.snap.jobs.some((j) => j.mine);
/** How many jobs run or wait in the workspace, and how many of them are mine. */
const counted = (s) => ({ all: jobsNow(s), mine: s.jobs.filter((j) => j.mine).length });

const chip = (inside, alone) => h('section', { key: 'chip', class: classes('panel is-lead start-chip', alone && 'is-alone'), 'aria-label': '正在到来的数据' },
  h('div', { key: 'core', class: 'start-core' }, inside), h('div', { key: 'asked', class: 'start-asked' }, ASKED.map(asked)));

/** The place of my cards, and the cards once they are there. */
function mine() {
  const got = arrived() ? holding() : null;
  if (!got || !got.list.length) return sockets(got ? '现在没有卡在用' : '我的卡', got ? { note: got.said } : (st.sent && !trouble() && long(st.sent)) || { note: ahead() });
  grow('full', 1500);
  if (st.full === 1 && got.list.some((x) => isRead(got, x))) grow('lit', 1200);
  return [h('div', { key: 'lead', class: 'lead' }, h('b', { class: 'big num' }, num(Math.round(got.list.length * st.full))), h('div', { class: 'lead-cap', role: 'status' }, h('small', null, got.said), '张卡在用')), core(got),
    // The key stands there from the first card on, so that nothing moves when they get their light.
    h('ul', { key: 'key', class: 'legend start-key' }, h('li', { key: 'ramp' }, rampKey('0', got.blind ? '1 天' : '100%', ...got.ramp), got.blind ? '已跑' : '利用率'), got.blind ? null : signs(got.list))];
}

/** What the signs on the cards say, those that there are: here they are seen for the first time. */
const signs = (list) => ['idle', 'stall', 'new', 'none'].map((k) => [k, list.filter((x) => x.state === k).length]).filter(([, n]) => n)
  .map(([k, n]) => h('li', { key: k }, k === 'none' ? swatch('var(--m2)') : icon(SIGNS[k], k === 'new' ? null : 'warn'), STATES[k], h('b', null, num(n))));

function ahead() {
  const sec = now() - st.sent;
  return trouble() ? '数据没有取到' : !st.sent && !known() ? '填好以后，十几秒就到这里' : !st.sent || sec < 3 ? '正在取数据，通常十几秒' : `正在取，已经 ${num(sec)} 秒，通常十几秒`;
}

/** Why there is no first round, and what to do about it. */
function halted(source) {
  const { error_kind: kind, error } = source, cure = cureOf(source);
  return sockets([levelIcon('critical'), kind === 'not_found' ? '没有这个工作空间' : isBarred(kind, error) ? '看不到这个工作空间' : kind === 'auth' ? 'sco 没有登录' : kindOf(kind, error) || '出错'], { note: h('span', { class: 'start-halt' },
    h('span', null, error), h('span', null, cure.text), (cure.commands || []).map(command),
    h('span', { class: 'start-do' }, button(refreshing.on ? '正在再试' : '再试一次', refresh, { disabled: refreshing.on }), cure.at ? button('去填', () => go('settings', { section: cure.at })) : null)) });
}

/** Whether something is known of a card. One that has just started has been read as well, though it has no light yet. */
const isRead = (got, x) => got.blind ? got.shade(x) !== null : !!x.state && x.state !== 'none';

const growing = new Set();
/** The cards are filled in once, when the first round is there, and light up once, when they have been read. */
function grow(what, ms) {
  if (st[what] || growing.has(what)) return;
  growing.add(what);
  after(() => animate(ms, (k) => st.set({ [what]: k }), () => growing.delete(what)));
}

/** My cards and requests, or without an account the cards of everybody. */
function holding() {
  const s = state.snap, me = savedValue('user_name');
  if (whose()) {
    const c = cards(), queue = waiting(), queued = sum(queue, (q) => q.gpus), list = c.list.slice().sort(c.blind ? (x, y) => y.age - x.age : byWork);
    const none = s.jobs.some((j) => j.mine) ? '我的任务都没有在用卡' : s.recent.some((j) => j.mine) ? `“${me}”没有在跑的任务` : SUBMIT;
    return Object.assign({}, c, { list, queue, said: queued ? `另有 ${num(queued)} 张在排队` : list.length ? '没有在排队的' : none });
  }
  const list = s.jobs.filter(isRunning).flatMap((j) => Array.from({ length: j.gpus || 0 }, (_, k) => ({ key: keyOf(j) + '#' + k, run: keyOf(j), title: titleOf(j), user: j.user, cluster: j.cluster_display || j.cluster, started: j.started })));
  return { list, queue: [], ramp: ['--m', 4], shade: () => null, said: list.length ? '整个工作空间，没有填账号' : '整个工作空间都没有在跑的任务' };
}

/** A handful of cards stand in the middle as plates of a good size; more of them take all the room. */
function roomFor(n) {
  const rows = n < 4 ? 1 : n < 7 ? 2 : 3, [wide, high] = n < 5 ? [33, 13.8] : [21, 12.4];
  return n > 12 ? null : { 'max-width': Math.ceil(n / rows) * wide + 1 + 'rem', 'max-height': rows * high + 1 + 'rem' };
}

function core(got) {
  const { list, queue } = got, places = list.length + sum(queue, (q) => q.gpus), n = Math.round(list.length * st.full), lit = Math.round(list.length * st.lit), by = new Map([...list, ...queue].map((x) => [x.key, x]));
  const one = (x, i) => {
    const on = i < lit, does = on && !got.blind && isRead(got, x) ? x.state : 'ok', rate = on && isNum(x.util) ? num(x.util) + '%' : '', fresh = does === 'new' ? STATES.new : '';
    return { key: x.key, v: on ? got.shade(x) : null, state: does, level: does === 'stall' && isNum(x.mem) ? x.mem / 100 : 0, label: [x.title, rate && '利用率 ' + rate, fresh].filter(Boolean).join('，'),
      name: x.title, tail: tailOf(x.title), text: rate || (isNum(x.started) ? spanMin((now() - x.started) / 60) : ''), word: fresh || (rate ? '' : '已跑') };
  };
  // Until a card is filled in, its place is an outline, like those of the requests, which stay that way.
  const groups = [{ id: 'core', name: '', cards: list.slice(0, n).map(one), queue: list.slice(n).map((x) => ({ key: 'to-' + x.key, gpus: 1 })).concat(queue) }];
  return h('div', { key: 'cards', class: 'start-well' }, h('div', { style: roomFor(places) }, h(Wall, { label: `${num(list.length)} 张卡在用，${got.said}`, groups, head: 0, max: places > 60 ? 64 : 92, numbers: places <= 60, ramp: got.ramp,
    tip: (key) => { const x = by.get(key); return !x ? null : x.user ? { title: x.title, note: `${x.user}，${clusterShort(x.cluster)}` } : x.state ? cardTip(x) : requestTip(x); },
    onPick: (key) => { const x = by.get(key); if (x) openRun(x.run, document.activeElement); } })));
}

/* ------------------------------------------------------- what is asked for */

const often = (key) => { const v = Number(savedValue(key)) || 0; return '每 ' + (v < 120 ? num(v) + ' 秒' : spanMin(v / 60)); };
const UNREAD = { disabled: '关掉了，可以在设置里打开', no_user: '没有填账号，分不出哪些卡是我的', unsupported: '这台电脑上读不了' };

/* `run` is the command that asks, `when` how often it does. `make` gives what came back: {n: a figure, text, note, more: whether there is
 * more to come}, or nothing yet; `off` says why it is not asked for. */
const ASKED = [
  { id: 'jobs', name: '任务', page: 'jobs', source: 'jobs_active', run: 'sco acp jobs list', when: () => often('poll_seconds'), make(s) {
    const { all, mine } = counted(s);
    return { n: num(all), text: '个任务', note: whose() ? `${num(mine)} 个是我的` : '整个工作空间' };
  } },
  { id: 'past', name: '历史', page: 'timeline', source: 'jobs_recent', run: 'sco acp jobs list --created-after', when: () => `近 ${num(Math.max(24, Number(savedValue('history_hours'))) + 24)} 小时`, make(s) {
    const b = backfill(), from = s.sources.jobs_recent.coverage_from;
    return !b || !b.pages ? null : { n: num(b.jobs), text: '个任务', note: b.done && isNum(from) ? `${stamp(from)} 起` : b.error ? '没取完，过 5 分钟再试' : '还在取', more: !b.done };
  } },
  { id: 'gpu', name: '显卡读数', page: 'wall', run: 'sco acp jobs exec nvidia-smi', when: () => often('gpu.interval_seconds'), off: () => UNREAD[state.snap.gpu.reason], make() {
    const got = holding(), { list } = got, read = got.blind ? 0 : list.filter((x) => isRead(got, x)).length;
    return !arrived() ? null : !list.length ? { text: '现在没有卡在用' } : !read ? null : { n: num(read), text: '张卡', note: read < list.length ? `${num(list.length - read)} 张还没采样` : '都读到了' };
  } },
  { id: 'cci', name: 'CCI 容器', page: 'cci', source: 'cci', run: 'sco cci apps list', when: () => often('cci_poll_seconds'), make(s) {
    const { running, apps } = s.summary.cci;
    return apps ? { n: num(running), text: '个开着', note: `共 ${num(apps)} 个` } : { text: '没有容器' };
  } },
  { id: 'afs', name: 'AFS', page: 'storage', source: 'afs', run: 'sco afs dir-quota list', when: () => often('afs_poll_seconds'), off: () => arrived() && state.snap.sources.afs.enabled === false ? '有任务挂过 AFS，才认得出卷' : null, make({ afs: a }) {
    // The source answered, and there is no such directory.
    return !a ? { text: '没有找到这个目录', note: '在设置里核对' } : isNum(a.used_pct) ? { n: num(Math.round(a.used_pct)) + '%', text: '已用', note: `${a.used_text} / ${a.quota_text}` } : { n: a.used_text, text: '已用' };
  } },
  { id: 'store', name: '对象存储', page: 'storage', run: 'S3 ListObjectsV2', when: () => often('aoss.poll_seconds'), off: () => savedValue('aoss.enabled') ? null : '没有打开，可以在设置里打开', make(s) {
    const done = s.aoss && s.aoss.enabled ? s.aoss.buckets.filter((b) => b.scan) : [], [value, size] = bytesParts(sum(done, (b) => b.scan.total_bytes));
    return !done.length ? null : { n: value, text: size, note: `${num(done.length)} 个桶` };
  } },
];

/** How that stands: `off`, `bad` (the source that failed) or `got`. When not even the jobs could be read, that is said once, in the place of the cards. */
function stands(a) {
  const s = a.source && state.snap.sources[a.source], off = a.off && a.off(), bad = !off && arrived() && s && s.ok === false && !fetched(a.source) ? s : null;
  return { off, bad, got: known() && !trouble() && !off && !bad && (!a.source || fetched(a.source)) ? a.make(state.snap) : null };
}
const comes = (a) => { const { off, bad, got } = stands(a); return !off && !bad && (!got || got.more); };

/** One line of it. What came back leads to its page. */
function asked(a) {
  const { off, bad, got } = stands(a);
  return h('a', { key: a.id, class: classes('start-row', got && 'is-here', off && 'is-off'), href: got ? '#' + a.page : null, onclick: got && st.sent ? (e) => { e.preventDefault(); e.stopPropagation(); enter(a.page); } : null },
    h('span', { class: 'start-sign' }, bad ? levelIcon('critical') : got && !got.more ? icon('tick') : off ? null : h('i')), h('strong', null, a.name),
    off ? null : [h('span', { key: 'when', class: 'start-when' }, a.when()), h('code', { key: 'run' }, a.run)],
    h('span', { key: 'got', class: 'start-got' }, off || (bad ? (kindOf(bad.error_kind, bad.error) || '出错') + '，会自动再试' : got ? [got.n ? h('b', { class: 'tab' }, got.n) : null, got.text, got.note ? h('small', null, got.note) : null] : known() && !trouble() ? '正在取' : null)));
}
