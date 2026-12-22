/* 设置: which project a run belongs to, what the panel asks for and how often, when it speaks up, and whether it works. */

import { h, classes, island } from '../core/dom.js';
import { after, invalidate, local, onDrawn } from '../core/app.js';
import { isDemo, post } from '../core/api.js';
import { cards } from '../core/cards.js';
import { renew, state, use } from '../core/data.js';
import { clamp, isNum, listed, now, num, pctText, spanSec, stamp, sum, when } from '../core/format.js';
import { composing, undoes } from '../core/keys.js';
import { projects } from '../core/names.js';
import { go, hashFor, route, setArgs } from '../core/router.js';
import { endOf, isActive, isQueued, isRunning, quoted, rowsOf, titleOf } from '../core/runs.js';
import { unit } from '../core/size.js';
import { backfill, fetched, kindOf, whyUnread } from '../core/status.js';
import { setTheme, theme } from '../core/theme.js';
import { wavesOf } from '../core/waves.js';
import { animate, calm, canvas, hideTip, pointer, ramp, showTip, told, tone } from '../charts/core.js';
import { outline, tile } from '../charts/tile.js';
import { empty, figure, levelIcon, longName, pending, since, stateText } from '../parts/bits.js';
import { button, search, seg } from '../parts/controls.js';
import { openRun } from '../parts/drawer.js';
import { begun, change, checked, command, config, cureOf, detailOf, findable, fold, jobsNow, line, lit, nameOf, pendingText, problem, remedy, row, rowId, runCheck, save, saveBar, savedValue, SECTIONS, there, tokens, unfold, unsaved, value } from '../parts/form.js';
import { icon } from '../parts/icons.js';
import { panel } from '../parts/panel.js';
import { moreButton, togglePop } from '../parts/pop.js';
import { copyText } from '../parts/share.js';
import { toast } from '../parts/toast.js';
import { folded, foldSide } from '../frame.js';

const REPO = 'https://github.com/Beiciccc/slai-sensecore-panel';
const st = local('settings', { at: 'projects', find: '', lit: null, all: false, test: null });

const MAKE = { projects: projectsSection, connection, collect, cards: cardsSection, store, notify, look, check, export: exports, about };
/** The settings of a section, without those an older backend does not know. */
const keysOf = ({ keys = [], more = [] }) => [...keys, ...more].filter(there);

export function view() {
  const a = config(), hits = found(), shown = SECTIONS.filter((s) => !hits || hits.some((r) => r.section === s.id));
  if (!a.data) return [contents(hits), h('section', { key: 'form', class: 'panel is-lead set-projects set-none' }, a.error ? pending(a, 0, () => renew('/api/config')) : h('div', { class: 'lead' }, h('b', { class: 'big is-word' }, '正在读设置')))];
  if (st.find) undoes(() => st.set({ find: '' }));
  return [contents(hits), h('form', { key: 'form', class: 'set-form', novalidate: true, onsubmit: (e) => { e.preventDefault(); keep(); } },
    shown.length ? shown.map((s) => MAKE[s.id](s, hits)) : h('section', { key: 'none', class: 'panel' }, empty(`没有叫“${st.find.trim()}”的设置`, { action: { text: '看全部', run: () => st.set({ find: '' }) } })), saveBar())];
}

async function keep() {
  if (await save(SECTIONS.map(keysOf))) toast('已保存', { kind: 'good' });
  else st.set({ find: '' });                      // the field with the mistake may be one the search has put aside
}

/* Leaving loses nothing, but what is not saved should not be forgotten either. */
let here = false;
onDrawn(() => {
  const n = here && route.page !== 'settings' ? unsaved().length : 0;
  here = route.page === 'settings';
  if (n) toast(`有 ${n} 项设置没保存`, { kind: 'warning', action: { text: '回去', run: () => go('settings') } });
});
window.addEventListener('beforeunload', (e) => { if (unsaved().length) e.preventDefault(); });

/* The figures beside the ways to send a message have no room in a narrow window, and the raised part of that choice is measured when the page is drawn. */
window.matchMedia('(max-width: 960px)').addEventListener('change', invalidate);

/* ------------------------------------------------------------------ the search */

/** The rows the search finds, the ones whose name is meant first; null while nothing is typed. The section itself stands among them when all of it is meant. */
function found() {
  const text = st.find.trim().toLowerCase(), words = text.split(/\s+/);
  const rank = ({ label, words: also }) => { const name = label.toLowerCase(), all = name + ' ' + also.toLowerCase(); return !words.every((w) => all.includes(w)) ? -1 : name === text ? 0 : name.startsWith(text) ? 1 : name.includes(words[0]) ? 2 : 3; };
  return text ? findable().map((r) => [rank(r), r]).filter(([n]) => n >= 0).sort((a, b) => a[0] - b[0]).map(([, r]) => r) : null;
}
/** Enter goes to the first of them, and everything else is there again. */
function toFirst(e, hits) {
  if (e.key !== 'Enter' || composing(e) || !hits || !hits.length) return;
  e.preventDefault();
  st.set({ find: '' });
  go('settings', { section: hits[0].section, at: hits[0].at });
}

/* ----------------------------------------------------- the list of the sections */

const panelOf = (id) => document.getElementById('panel-set-' + id);

function contents(hits) {
  return h('nav', { key: 'toc', class: 'set-toc', 'aria-label': '设置的各个部分', ref: follow },
    h('div', { key: 'find', class: 'set-seek', onkeydown: (e) => toFirst(e, hits) }, search({ id: 'set-find', label: '找设置', value: st.find, onChange: (find) => st.set({ find }) })),
    SECTIONS.map((s) => {
      const { id, title } = s, n = unsaved(keysOf(s)).length;
      return h('button', { key: id, type: 'button', 'aria-current': st.at === id ? 'true' : null, disabled: !!hits && !hits.some((r) => r.section === id), onclick: () => { asked = id; setArgs({ section: id, at: null }, true); jump(id); } }, title, n ? h('i', { title: `${n} 项没保存` }) : null);
    }));
}

/* The address names the section on screen, and `at` a row in it. An address that names another one leads there, also while the page is open. */
let asked = null;
onDrawn(() => {
  if (route.page !== 'settings' || !document.getElementById('main')) { asked = null; return; }
  const { section, at } = route.args, id = section || at || null, want = section && at ? id + '/' + at : id, back = asked === null && document.getElementById('main').scrollTop > 0;
  if (want === asked || !SECTIONS.some((s) => s.id === id)) return;
  if (!panelOf(id)) { if (st.find) st.set({ find: '' }); return; }
  asked = want;
  if (back) st.set({ at: id });                  // Back has its own place in the page
  else if (want !== id) light(id, at);
  else jump(id, true);
});

let out = 0;
/** Bring a row into the middle of the window and light it for a moment; what it holds gets the focus. */
function light(id, at) {
  unfold(at);
  lit.set({ at });
  st.set({ at: id });
  quiet = Date.now() + 900;
  clearTimeout(out);
  out = setTimeout(() => { lit.set({ at: null }); if (route.page === 'settings' && route.args.at === at) { asked = id; setArgs({ at: null }, true); } }, 2400);
  after(() => {
    const el = document.getElementById(rowId(at)), inside = el && el.querySelector('input, button, a');
    if (el) el.scrollIntoView({ block: 'center', behavior: calm() ? 'auto' : 'smooth' });
    if (inside) inside.focus({ preventScroll: true });
  });
}

/* The list follows the scrolling: the section at a line in the upper part of the window. Where there is less than a window
 * left to scroll the line goes down to the bottom, so that the short sections at the end have their turn too. */
let quiet = 0, rest = 0;
function follow(nav) {
  const main = document.getElementById('main');
  if (!main) return;
  const see = () => {
    if (!nav.isConnected) { main.removeEventListener('scroll', see); return; }
    if (Date.now() < quiet) return;
    const tall = main.clientHeight, left = main.scrollHeight - tall - main.scrollTop, line = main.getBoundingClientRect().top + tall * .2 + Math.max(0, tall * .8 - left);
    st.set({ at: SECTIONS.map((s) => s.id).filter((id) => { const p = panelOf(id); return p && p.getBoundingClientRect().top <= line + 1; }).pop() || SECTIONS[0].id });
    clearTimeout(rest);
    rest = setTimeout(() => { if (nav.isConnected && asked !== st.at) { asked = st.at; setArgs({ section: asked, at: null }, true); } }, 250);
  };
  main.addEventListener('scroll', see, { passive: true });
}

function jump(id, now) {
  const p = panelOf(id);
  if (!p) return;
  quiet = Date.now() + 900;                       // the way there is not a choice of sections
  st.set({ at: id });
  p.scrollIntoView({ block: 'start', behavior: now || calm() ? 'auto' : 'smooth' });
}

/* ------------------------------------------------------------ the sections */

/** A section: its name and what is known about it now at the left, its settings at the right. */
const section = ({ id, title }, side, ...rows) => panel({ id: 'set-' + id, key: id, title, class: 'set-part', end: side }, h('div', { key: 'rows', class: 'set-rows' }, rows));

/** Whether the search finds a row; the section's own name finds all of them. */
const meant = ({ id }, hits) => (at) => !hits || hits.some((r) => r.section === id && (r.at === at || r.at === null));

/** The settings of a section, or those the search finds in it. `words`: what is known about them; `after`: lines before the rarely used ones. */
function rowsFor(s, hits, words = {}, ...lines) {
  const one = (k) => row(k, words[k]), shown = keysOf(s).filter(meant(s, hits));
  return shown.length < keysOf(s).length ? [shown.map(one), lines] : [s.keys.filter(there).map(one), lines, s.more ? fold(s.id, s.more) : null];
}

/** A figure that belongs to a section, and the lines under it. */
const fact = (value, unitText, ...lines) => [figure(value, unitText), lines.filter(Boolean).map((text, i) => h('p', { key: i }, text))];
const fault = (level, text) => h('p', { class: 'set-fault' }, levelIcon(level), h('span', null, text));

function connection(s, hits) {
  const { snap } = state, a = snap.sources && snap.sources.jobs_active;
  const side = !a || snap.setup_required ? null : a.ok === false ? broken(a)
    : isNum(a.updated_at) ? fact(num(jobsNow(snap)), '个任务', ['整个工作空间，', since(a.updated_at, '取到')]) : h('p', null, '正在取第一轮');
  return section(s, side, rowsFor(s, hits));
}
/** Why the platform does not answer, and what to do about it. */
function broken(source) {
  const cure = cureOf(source);
  return [fault('critical', `${kindOf(source.error_kind, source.error) || '出错'}：${source.error}`), cure.text ? h('p', { key: 'cure' }, cure.text) : null, (cure.commands || []).map(command)];
}

/** How far back the panel knows the jobs. */
function reach() {
  const b = backfill(), from = b && state.snap.sources.jobs_recent.coverage_from, days = (now() - from) / DAY;
  if (!b) return null;
  if (!b.done) return h('p', null, b.error ? '历史没取完，过 5 分钟再试' : `正在取历史，已有 ${num(b.pages || 0)} 页`);
  return isNum(from) ? fact(num(days, days < 9.5 ? 1 : 0), '天', `任务记录，${stamp(from)} 起`) : null;
}
function collect(s, hits) { return section(s, reach(), rowsFor(s, hits)); }

function cardsSection(s, hits) {
  const g = state.snap.gpu || {}, r = g.round, early = r && r.aborted;
  const side = g.reason ? h('p', null, g.reason_text) : r && isNum(r.finished_at) ? [readCards(cards(), r), early ? fault('warning', `这一轮提前停了：${kindOf(early) || early}`) : null] : null;
  return section(s, side, rowsFor(s, hits));
}

/** How many of my cards have been read, what is in the way of the others, and when the round `r` was. */
function readCards({ list, pending, blind }, r) {
  const why = (c) => c.missed ? whyUnread(c.missed.kind) : c.util !== null ? null : isNum(c.was) ? '读数旧了' : '还没采样', by = new Map();
  for (const c of list) by.set(why(c), (by.get(why(c)) || 0) + 1);
  const read = by.get(null) || 0, rest = [...by].filter(([text]) => text).sort((a, b) => b[1] - a[1]).map(([text, n]) => `${num(n)} 张${/^\w/.test(text) ? ' ' : ''}${text}`);
  const took = isNum(r.duration_s) ? r.duration_s : r.finished_at - r.started_at, done = [since(r.finished_at, '读完'), `，用了 ${took < 120 ? num(Math.max(1, took)) + ' 秒' : spanSec(took)}`], round = h('p', { key: 'done' }, done);
  // `blind`: there was a round, but its readings cannot be had.
  return pending || !fetched('jobs_active') ? null : blind ? round : !list.length ? [h('p', { key: 'none' }, '现在没有卡在用'), round]
    : fact(rest.length ? `${num(read)}/${num(list.length)}` : num(read), '张卡', ...(rest.length ? rest : [read > 1 ? '都读到了' : '读到了']), done);
}

function store(s, hits) {
  const a = state.snap.aoss, used = a && a.requests_month, c = a && a.credentials;
  // A key that others on this computer can read is not a safe one, and one that cannot be read is not a missing one.
  const open = c && c.readable && c.private === false, shut = c && c.exists && !c.readable;
  const key = c && meant(s, hits)('aoss.key') ? line('aoss.key', open || shut ? command(`chmod 600 ${quoted(c.path)}`) : c.readable ? [levelIcon('good'), h('span', null, '已找到')] : command(c.key_command),
    open ? [levelIcon('warning'), '这台电脑上的其他人也能读这个文件，收紧它的权限'] : shut ? [levelIcon('warning'), `${c.path} 在，但是读不了，改一下它的权限`] : c.readable ? c.path : `${c.path ? c.path + ' 还没有。' : ''}AccessKey 只写进本机的这一个文件，在终端里按提示输入`) : null;
  return section(s, used ? fact(num(used.requests), '次请求', '本月，计入学院的额度') : null, rowsFor(s, hits, {}, key));
}

/* What there would have been to tell in the last 24 hours, by the switch it hangs on: {key: [times]}. `waves`: how many waves took
 * something of mine; `left`: after how many of them there was a name that nobody had asked for again ten minutes later; `alone`: the times of
 * the runs that were taken outside of one. */
const LOST = 'notify.job_reclaimed', FAILED = 'notify.job_failed', LATE = 'notify.queue_long_minutes';
const COUNTED = ['notify.job_running', 'notify.job_finished', LOST, FAILED, LATE];
const news = { answer: null, minutes: 0, out: null };
function newsOf(answer, minutes) {
  if (news.answer === answer && news.minutes === minutes) return news.out;
  const t = now(), out = Object.fromEntries(COUNTED.map((k) => [k, []])), add = (key, at) => { if (at > t - DAY && at <= t) out[key].push(at); };
  const waves = wavesOf(answer.waves).filter((w) => w.t_end > t - DAY), waveOf = (r, end) => waves.find((w) => w.cluster === r.cluster && end >= w.t && end <= w.t_end), asked = new Map(), lost = [];
  out.alone = [];
  for (const r of rowsOf(answer)) {
    const end = endOf(r), late = r.created + minutes * 60, taken = r.phase === 'failed' && r.reclaimed;
    if (isNum(r.started)) add('notify.job_running', r.started);
    if (isNum(end)) add(taken ? LOST : r.phase === 'failed' ? FAILED : 'notify.job_finished', end);
    if (r.created > t - 2 * DAY) asked.set(titleOf(r), [...(asked.get(titleOf(r)) || []), r.created]);
    if (taken && waveOf(r, end)) lost.push([waveOf(r, end), r]);
    else if (taken) add('alone', end);
    if (minutes > 0 && late < (r.started || end || t)) add(LATE, late);
  }
  const left = lost.filter(([w, r]) => w.t_end + 600 < t && !(asked.get(titleOf(r)) || []).some((at) => at > r.created && at <= w.t_end + 600));
  return Object.assign(news, { answer, minutes, out: Object.assign(out, { waves: waves.length, left: new Set(left.map(([w]) => w)).size }) }).out;
}

/** How many messages that makes, by the way they are sent: {each, 10min, waves}. With the last one my own failures are still told, each by itself. In every way a wave is one message, what it left behind another one,
 * and what waits too long is told at once. */
function messagesOf(all, on) {
  const at = ['notify.job_running', 'notify.job_finished', FAILED].filter(on).flatMap((k) => all[k]).concat(on(LOST) ? all.alone : []).sort((a, b) => a - b), always = (on(LOST) ? all.waves + all.left : 0) + (on(LATE) ? all[LATE].length : 0);
  // Ten minutes begin with the round of the panel that learns of something.
  const every = Number(value('poll_seconds')) || 30;
  let slots = 0, until = 0;
  for (const t of at.map((x) => Math.ceil(x / every) * every)) if (t >= until) { slots++; until = t + 600; }
  return { each: at.length + always, '10min': slots + always, waves: always + (on(FAILED) ? all[FAILED].length : 0) };
}

function notify(s, hits) {
  const a = runsOf(), all = known(a) ? newsOf(a.data, Number(value(LATE)) || 0) : null, split = there(LOST), said = {}, on = (k) => value(k === LOST && !split ? FAILED : k) !== false;
  const speaks = value('notify.enabled'), way = there('notify.digest') ? value('notify.digest') : null, ways = all && messagesOf(all, on);
  // One switch for both, where the backend has no other.
  const times = (k) => k === FAILED && !split ? [...all[LOST], ...all[FAILED]] : all[k], shown = COUNTED.filter(there);
  const most = all ? Math.max(1, ...shown.map((k) => times(k).length)) : 0;
  if (all) for (const k of shown) said[k] = often(k, times(k), most, !speaks || !on(k) || (way === 'waves' && ![LOST, LATE, FAILED].includes(k)));
  if (all) said['notify.digest'] = Object.fromEntries(Object.keys(ways).map((k) => [k, num(ways[k])]));
  const n = !all || !speaks ? 0 : way in ways ? ways[way] : sum(shown.filter(on), (k) => times(k).length);
  return section(s, [all ? fact(num(n), '条', '近 24 小时，按现在的开关') : null, button(st.test === 'busy' ? '正在发' : '发一条试试', tryNotice, { disabled: st.test === 'busy' }),
    st.test && st.test !== 'busy' ? h('p', { key: 'said', class: 'set-fault', role: 'status' }, levelIcon(st.test.level), h('span', null, st.test.text)) : null], rowsFor(s, hits, said));
}

/** How often something happened, as a bar on the one scale of all of them; pointed at, it names the hour with the most. */
function often(key, times, most, off) {
  const tip = () => {
    const by = new Map();
    for (const t of times) { const hour = Math.floor(t / 3600) * 3600; by.set(hour, (by.get(hour) || 0) + 1); }
    const [hour, n] = [...by].sort((a, b) => b[1] - a[1])[0] || [];
    return { title: `${nameOf(key)}，近 24 小时 ${num(times.length)} 次`, note: n > 1 ? `最多的一小时：${when(hour)} 起，${num(n)} 次` : null };
  };
  return h('span', Object.assign({ class: classes('set-often', (off || !times.length) && 'is-off') }, told(tip)), times.length ? h('i', { style: { '--n': times.length / most } }) : null, h('b', null, num(times.length)), '次');
}

const SENT = {
  osascript: '已经交给系统。没有弹出来的话，在系统设置的通知里允许“脚本编辑器”',
  'notify-send': '已经交给桌面。没有弹出来的话，看系统的通知设置',
  'powershell-toast': '已经交给系统。没有弹出来的话，看系统的通知设置',
  'native-shell': '已经交给 macOS 应用，最多等 15 秒。没有弹出来的话，看系统的通知设置',
  'desktop-shell': '已经交给桌面应用，几秒内弹出来。没有的话，看系统的通知设置',
};
async function tryNotice() {
  st.set({ test: 'busy' });
  try {
    const { method } = await post('/api/notify-test');
    st.set({ test: method === 'none' ? { level: 'warning', text: '这台电脑没有能用的通知方式，事件页仍会记录' } : { level: 'good', text: SENT[method] || '已经发出' } });
  } catch (e) { st.set({ test: { level: 'critical', text: '没有发出去：' + e.message } }); }
}

function look(s, hits) {
  const is = meant(s, hits);
  return section(s, null, is('look.theme') ? line('look.theme', seg({ label: '颜色', value: theme(), options: [['auto', '跟随系统'], ['light', '浅色'], ['dark', '深色']], onChange: setTheme })) : null,
    is('look.side') ? line('look.side', seg({ label: '侧栏', value: folded(), options: [[false, '展开'], [true, '只留图标']], onChange: foldSide }), '窗口窄的时候总是只留图标') : null);
}

function check(s) {
  const { list, busy, error, at } = checked, good = (list || []).filter((c) => c.ok).length;
  const side = list ? fact(num(good) + '/' + num(list.length), '项通过', since(at)) : null;
  return section(s, side, line('check.run', button(busy ? '正在检查' : list ? '再查一次' : '开始检查', runCheck, { disabled: busy }), '只读，要十几秒'),
    error ? h('p', { key: 'error', class: 'set-wrong', role: 'alert' }, icon('critical'), h('span', null, error)) : null, (list || []).map(checkRow));
}

/** What was looked at, and at the edge of the controls what was found, and what to do about it. */
function checkRow(c) {
  const cure = remedy(c), level = c.ok ? 'good' : c.warn ? 'warning' : 'critical';
  return h('div', { key: c.name, class: classes('set-row is-check', !c.ok && 'is-bad') }, h('div', { class: 'set-name' }, levelIcon(level), h('span', null, c.name)),
    h('div', { class: 'set-is' }, h('p', null, detailOf(c)), cure ? [cure.text ? h('p', null, cure.text) : null, (cure.commands || []).map(command), cure.at ? button('去填', () => jump(cure.at)) : null] : null));
}

const CUT = 300;                                  // the snapshot carries no more of the runs that ended than its newest
/** The jobs that ended, as their file has them. When there are more than the snapshot carries, the file itself is asked for once and counted. */
function ended(hours) {
  const near = state.snap.recent || NONE, a = near.length < CUT ? {} : use('/api/export', { what: 'recent', fmt: 'json', hours }, { every: 300 }), list = Array.isArray(a.data) ? a.data : near;
  return list.length === CUT ? `最近结束的 ${num(CUT)} 个，${when(Math.min(...list.map(endOf)))} 起` : `近 ${num(hours)} 小时结束的 ${num(list.length)} 个`;
}

/* What a file does not hold, for whoever passes it on. */
const HOLDS = '只有名单和数字，没有启动命令和环境变量。所有人的都在里面';
function exports(s, hits) {
  const { jobs, recent, users, clusters } = state.snap, hours = savedValue('history_hours'), count = (list, of) => list && fetched('jobs_active') ? `${num(list.length)} ${of}` : null;
  const said = { 'export.active': count(jobs, '个'), 'export.recent': (recent && recent.length) || fetched('jobs_active') ? ended(hours) : null, 'export.users': count(users, '人'), 'export.clusters': count(clusters, '个') };
  return section(s, h('p', null, HOLDS), s.lines.filter(([at]) => meant(s, hits)(at)).map(([at, name]) => { const what = at.split('.')[1]; return line(at, ['csv', 'json'].map((fmt) =>
    h('a', { key: fmt, class: 'btn', href: `/api/export?what=${what}&fmt=${fmt}${what === 'recent' ? '&hours=' + hours : ''}`, download: true, 'aria-label': `${name}，${fmt.toUpperCase()}` }, fmt.toUpperCase())), said[at]); }));
}

function about(s, hits) {
  const a = use('/api/about', null, { every: 0 }), d = a.data || {}, is = meant(s, hits);
  const place = (at, text, said) => text && is(at) ? line(at, h('button', { type: 'button', class: 'set-cmd', title: '复制', onclick: () => copyText(text, said) }, h('span', null, text.replace('https://', '')), icon('copy'))) : null;
  return section(s, d.version ? [h('b', { class: 'set-version' }, d.version), h('p', null, 'SLAI 算力面板'), isDemo() ? h('p', null, '演示数据，不连平台') : null, d.python ? h('p', null, 'Python ' + d.python) : null] : null,
    is('about.reads') ? line('about.reads', null, '只查任务、容器和存储，在我自己的任务里读显卡和日志。不交任务，也不停任务，不读 sco 的 AccessKey' + (savedValue('aoss.enabled') ? '。对象存储只列设置里的桶，它的 AccessKey 不显示，也不写进日志' : '')) : null,
    place('about.data', d.data_dir, '已复制数据目录'), place('about.repo', d.repo || REPO, '已复制仓库地址'));
}

/* ------------------------------------------------- which project a name leads to */

/* What the backend makes of the rules, once more, so that the effect of a beginning is seen while it is typed: first_word, _find,
 * fit and _share of scpanel/projects.py. */
const FIRST = /^([A-Za-z][A-Za-z0-9]{0,15})(?:[-_.]|$)/;
const PROSE = /[\s/\\:：]|[a-z0-9]\.(?:com|net|org|cn|app|io)(?![a-z0-9])/i;
const MADE_UP = /^pt-[a-z0-9]{8,}$/, AUTO_ID = /^[a-z][a-z0-9]{0,15}(?:-auto)*$/;
const SLOTS = [0, 1, 2, 3, 4, 5, 6, 7], MIN_RUNS = 3, KEEP = 3 * 86400;

function firstWord(name) {
  const m = FIRST.exec(name);
  if (!m || [...name].length > 63 || PROSE.test(name) || name.split(/[-_.]+/).filter((w) => /^\p{L}{2,}$/u.test(w)).length > 7) return null;
  return /^\d+$/.test(m[1].slice(1)) ? m[1][0] : m[1];
}

/** The id the backend will give a rule that has none yet. */
function idFor(prefix, taken) {
  const cut = (s, n) => s.slice(0, n).replace(/^-+|-+$/g, ''), base = cut(prefix.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, ''), 32) || 'project';
  let id = base;
  for (let n = 2; taken.has(id); n++) id = `${cut(base, 29)}-${n}`;
  return id;
}

/** The hour a run was last seen in, as the backend rounds it. */
const seenAt = (r, t) => { const end = endOf(r); return Math.floor((end === null ? t : Math.min(end, t)) / 3600) * 3600; };

/** Every name once: {name, low, word, runs, live, seen}. `word` is what it is grouped by when no rule wants it. */
function namesIn(runs, t) {
  const by = new Map();
  for (const r of runs) {
    const name = titleOf(r), bare = !r.display_name || (name === r.name && MADE_UP.test(name)), key = name + (bare ? ' ' : '');
    let x = by.get(key);
    if (!x) by.set(key, x = { name, low: name.toLowerCase(), bare, word: bare ? null : firstWord(name), runs: [], live: false, seen: 0 });
    x.runs.push(r);
    x.live = x.live || endOf(r) === null;
    x.seen = Math.max(x.seen, seenAt(r, t));
  }
  return [...by.values()];
}

/** The projects as the backend has them now: {id, slot, seen, known}. What was large once keeps its colour. */
function givenBy(projects, runs, t) {
  const by = new Map(projects.filter((p) => isNum(p.slot)).map((p) => [p.id, { id: p.id, slot: p.slot, auto: p.auto, n: 0, live: false, seen: p.auto ? 1 : 0 }]));
  for (const r of runs) {
    const p = by.get(r.project);
    if (p) { p.n++; p.live = p.live || endOf(r) === null; p.seen = Math.max(p.seen, seenAt(r, t)); }
  }
  return [...by.values()].map((p) => Object.assign(p, { known: p.n >= MIN_RUNS || (p.auto && !p.live) }));
}

/** How long the longest of the beginnings is that a name has. */
const longestOf = (begin, x) => Math.max(0, ...begin.filter((p) => x.low.startsWith(p)).map((p) => p.length));
const group = (id, name, o) => Object.assign({ id, name, names: [], n: 0, live: false, seen: 0, slot: null }, o);
function put(g, x) {
  g.names.push(x);
  g.n += x.runs.length;
  g.live = g.live || x.live;
  g.seen = Math.max(g.seen, x.seen);
}

/**
 * {ruled, auto, rest}: a group for every rule ({id, name, slot, begin}), for every first word that is common enough, and what
 * is left over. `given`: the projects as the backend has them now, whose colours stay.
 */
function sorted(names, rules, given, t) {
  const taken = new Set(['other', ...rules.map((r) => r.id).filter(Boolean)]);
  const ruled = rules.map((r) => { const id = r.id || (r.begin.length ? idFor(r.begin[0], taken) : null); taken.add(id); return group(id, r.name, { rule: r, begin: r.begin, lost: 0, even: false, to: new Map() }); });
  const words = new Map(), rest = group('other', '其他'), ids = new Set(ruled.map((g) => g.id));
  for (const x of names) {
    // The longest beginning wins, and of two equal ones the first.
    const fits = ruled.map((g) => [g, longestOf(g.begin, x)]).filter(([, n]) => n), [best, most] = fits.reduce((a, b) => b[1] > a[1] ? b : a, [null, 0]);
    for (const [g, n] of fits) if (g !== best) { g.lost += x.runs.length; g.even = g.even || n === most; g.to.set(best, (g.to.get(best) || 0) + x.runs.length); }
    if (best || !x.word) { put(best || rest, x); continue; }
    let id = x.word.toLowerCase();
    while (ids.has(id)) id += '-auto';                       // the prefixes of that rule leave this name out on purpose
    if (!words.has(id)) words.set(id, group(id, x.word, { word: x.word }));
    put(words.get(id), x);
  }
  const slots = share(ruled, words, given, t);
  for (const g of [...ruled, ...words.values()]) {
    g.slot = slots.has(g.id) ? slots.get(g.id) : null;
    if (g.slot === null) for (const x of g.names) put(rest, x);
  }
  return { ruled, auto: [...words.values()].filter((g) => g.slot !== null).sort((a, b) => b.n - a.n), rest };
}

/** Who has which of the eight colours: {id → slot}. */
function share(ruled, words, given, t) {
  const slots = new Map(), of = new Map([...ruled, ...words.values()].map((g) => [g.id, g])), rule = (id) => of.has(id) && !!of.get(id).rule;
  const free = () => { const used = new Set(slots.values()); return SLOTS.find((s) => !used.has(s)); };
  for (const g of ruled) if (isNum(g.rule.slot)) slots.set(g.id, g.rule.slot);
  const fixed = new Set(slots.keys()), old = new Map(), begin = ruled.flatMap((g) => g.begin);
  for (const p of given) {
    if (fixed.has(p.id) || !(rule(p.id) || (p.seen && AUTO_ID.test(p.id))) || [...slots.values()].includes(p.slot)) continue;
    slots.set(p.id, p.slot);
    old.set(p.id, p);
  }
  for (const g of ruled) if (!slots.has(g.id) && free() !== undefined) slots.set(g.id, free());

  const large = (g) => g.live || g.n >= MIN_RUNS, claimed = (id) => begin.some((p) => id.startsWith(p) || (firstWord(p) === id));
  for (const id of [...slots.keys()]) {
    const g = of.get(id);
    if (!(rule(id) || (g && large(g)) || (((old.get(id) || {}).known || (g && g.n >= MIN_RUNS)) && (g || !claimed(id))))) slots.delete(id);
  }
  const seen = (id) => (of.has(id) && of.get(id).seen) || (old.get(id) || {}).seen || 0;
  const rank = (id) => fixed.has(id) ? [3, 0] : seen(id) < t - KEEP ? [0, seen(id)] : [rule(id) ? 2 : 1, 0];
  const less = (a, b) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1; return 0; };
  const waiting = [...ruled, ...[...words.values()].filter(large).sort((a, b) => a.id < b.id ? -1 : 1)].filter((g) => !slots.has(g.id)).sort((a, b) => b.n - a.n).map((g) => g.id);
  waiting.sort((a, b) => less([rank(b)[0], seen(b)], [rank(a)[0], seen(a)]));
  for (const id of waiting) {
    let slot = free();
    if (slot === undefined) {
      const last = [...slots.keys()].sort((a, b) => less([...rank(a), seen(a), a], [...rank(b), seen(b), b]))[0];
      if (less(rank(id), rank(last)) <= 0) continue;
      slot = slots.get(last);
      slots.delete(last);
    }
    slots.set(id, slot);
  }
  return slots;
}

/* ------------------------------------------------------------- the rules as they are typed */

const keyOf = (r) => r.key || r.id;
const fieldOf = (key) => 'prefix-' + key;
/** What a rule catches: its prefixes, and the one that is being typed. */
const beginnings = (r) => [...r.prefixes, (pendingText[fieldOf(keyOf(r))] || '').trim()].filter(Boolean).map((p) => p.toLowerCase());
const setRules = (list) => change('projects', list);
const setRule = (key, patch) => setRules(value('projects').map((r) => keyOf(r) === key ? Object.assign({}, r, patch) : r));

/** What the names of a group begin with, down to the mark after it: "tmp-" rather than "tmp". k7 and k8 stand for themselves. */
function beginningsOf(g) {
  if (!g.word) return g.begin;
  const cut = (re) => [...new Map(g.names.map((x) => { const t = re.exec(x.name)[0]; return [t.toLowerCase(), t]; })).values()];
  const marked = cut(new RegExp(`^${g.word}[-_.]?`, 'i')), counted = g.word.length === 1 ? cut(/^.\d*[-_.]?/) : [];
  return marked.length === 1 && marked[0] !== g.word ? marked : counted.length && counted.length <= 8 ? counted : [g.word];
}

let made = 0;
/** A new rule at the end of the list, ready for its name. Its colour is one nobody has, else that of the smallest group the
 * backend has made by itself. */
function addRule(o = {}) {
  const key = 'new-' + ++made, { ruled, auto } = groups.out, taken = new Set([...ruled, ...auto].map((g) => g.slot));
  const slot = SLOTS.find((s) => !taken.has(s)) ?? (auto.length ? auto[auto.length - 1].slot : undefined);
  setRules(value('projects').concat(Object.assign({ key, name: '', prefixes: [], slot }, o)));
  after(() => { const f = document.getElementById('name-' + key); if (f) { f.focus(); f.select(); } });
}
const toRule = (g) => addRule(Object.assign({ name: g.word || '', prefixes: beginningsOf(g) }, g.slot === null ? null : { id: g.id, slot: g.slot }));

/** The names of one project go over to another. */
function join(to, prefixes, gone) {
  setRules(value('projects').filter((r) => keyOf(r) !== gone).map((r) => keyOf(r) === to ? Object.assign({}, r, { prefixes: [...new Set([...r.prefixes, ...prefixes])] }) : r));
}

/* ------------------------------------------------------------------- 项目 */

const DAYS = 14, DAY = 86400, NONE = [];
/** How far back the runs go: not further than what is kept. */
const span = () => Math.min(DAYS, savedValue('retention_days'));
/** Whether an answer about the runs says something: an empty one does so only after the first round. */
const known = (a) => !!a.data && (rowsOf(a.data).length > 0 || fetched('jobs_active'));
const runsOf = () => use('/api/runs', { hours: span() * 24 }, { every: 300, slot: 'runs for the rules' });
const spanText = () => runsOf().data ? `近 ${span()} 天` : '近期';

/** My runs, or what the snapshot knows of them while the history cannot be read. */
let few = { of: null, list: NONE };
function myRuns(a) {
  if (a.data || !a.error) return a.data ? rowsOf(a.data) : null;
  const s = state.snap;
  if (few.of !== s) few = { of: s, list: [...(s.jobs || []), ...(s.recent || [])].filter((j) => j.mine) };
  return few.list;
}

/** The projects the backend knows now, those without work of today too. */
const given = () => { const a = runsOf().data; return [...new Map([...((a && a.projects) || []), ...projects()].map((p) => [p.id, p])).values()]; };

const groups = { on: [], names: [], given: [], out: { ruled: [], auto: [], left: [], rest: group('other', '其他'), lanes: { groups: [], rest: null } } };
/** The groups for the rules as they are typed now; worked out again only when something of it changed. */
function groupsNow(runs) {
  const rules = value('projects'), list = runs || NONE, text = rules.map(beginnings).join(' '), on = [list, rules, text];
  if (on.every((d, i) => d === groups.on[i])) return groups.out;
  const t = now();
  if (list !== groups.on[0]) { groups.names = namesIn(list, t); groups.given = givenBy(given(), list, t); }
  groups.on = on;
  const out = groups.out = sorted(groups.names, rules.map((r) => Object.assign({}, r, { key: keyOf(r), begin: beginnings(r) })), groups.given, t);
  const plain = out.ruled.filter((g) => g.slot === null && g.n);              // no colour was left for these: elsewhere they are 其他
  out.left = leftovers(out.rest, plain);
  out.lanes = lanesOf(out, plain);
  out.first = [out.lanes.rest, ...out.lanes.groups];
  out.last = [...out.lanes.groups, out.lanes.rest];
  out.count = { run: 0, wait: 0, past: 0 };
  for (const r of list) out.count[isQueued(r) ? 'wait' : isActive(r) ? 'run' : 'past']++;
  out.running = [...out.ruled, ...out.auto].filter((g) => isNum(g.slot) && g.names.some((x) => x.runs.some(isRunning))).slice(0, 3);
  return out;
}

/** What is left over, by how the names begin, the most first: smoke6 and smoke10 are both "smoke". A name that begins with
 * another script cannot be asked for and stands last. The names of the `plain` rules have been asked for. */
function leftovers(rest, plain) {
  const by = new Map(), ruled = new Set(plain.flatMap((g) => g.names));
  for (const x of rest.names) {
    if (ruled.has(x)) continue;
    const made = x.bare && MADE_UP.test(x.name), word = x.word && x.word.length > 1 ? x.word.replace(/\d+$/, '') : x.word;
    const begin = made ? 'pt-' : word || (/^[-_.]*[A-Za-z0-9]+[-_.]?/.exec(x.name) || [''])[0].slice(0, 40), id = begin.toLowerCase();
    if (!by.has(id)) by.set(id, group(id, begin, { word, begin: [begin], made }));
    put(by.get(id), x);
  }
  return [...by.values()].sort((a, b) => !a.id - !b.id || b.n - a.n || (a.id < b.id ? -1 : 1));
}

const MOST = 12;
const blockOf = (g) => ({ id: g.id, runs: byAge(g) });

/** A lane for every row: the groups, and what is left over. There the beginnings with the most runs stand apart and the others
 * together, and the runs of the `plain` rules lie there too. */
function lanesOf({ ruled, auto, left }, plain) {
  const few = left.length > MOST ? [{ id: null, runs: byAge({ names: left.slice(MOST).flatMap((g) => g.names) }) }] : [];
  return { groups: [...ruled, ...auto].map((g) => ({ id: g.id, slot: g.slot, blocks: plain.includes(g) ? [] : [blockOf(g)] })),
    rest: { id: 'other', slot: null, blocks: [...left.slice(0, MOST).map(blockOf), ...few, ...plain.map(blockOf)] } };
}

/** Runs from the oldest to the newest; the ones that run stand after them, and the ones that wait at the end. */
function byAge(g) {
  const turn = (r) => isQueued(r) ? 2 : isActive(r) ? 1 : 0;
  return g.names.flatMap((x) => x.runs).sort((a, b) => turn(a) - turn(b) || a.created - b.created);
}

/* What is left over asks for something and stands first. While the rules are being changed the rows keep their places. */
let ahead = false;

function projectsSection() {
  const a = runsOf(), runs = myRuns(a), out = groupsNow(runs), { ruled, auto, rest, left, lanes } = out;
  // How many runs there are; null while that is not known.
  const all = runs && (runs.length || fetched('jobs_active')) ? runs.length : null, bare = !!runs && !all, bad = problem('projects');
  if (!unsaved(['projects']).length) ahead = rest.n > 0;
  const other = ahead || rest.n ? restRow(rest, left, all) : null;
  return panel({ id: 'set-projects', key: 'projects', label: '项目', class: 'is-lead set-projects', start: projectsLead(runs, all, out) },
    a.error && !a.data ? h('p', { key: 'less', class: 'set-wrong is-warning' }, icon('warning'), h('span', null, `历史读不出来，这里只有近期的任务。${a.error.message || ''}`)) : null,
    bad && !/^项目 \d/.test(bad) ? h('p', { key: 'bad', class: 'set-wrong', role: 'alert' }, icon('critical'), h('span', null, bad)) : null,
    all === 0 ? h('p', { key: 'none', class: 'rule-none' }, ruled.length ? '任务来了，名字这样开头的就分到这些项目里。别的先按名字的开头自动分好' : '不定规则也行：任务来了，先按名字的开头自动分好，再在这里改名、合并、换颜色') : null,
    // Without a single run there is nothing to see of the rules, only what they say.
    h('div', { key: 'rules', class: classes('rules', bare && 'is-bare', !runs && 'is-coming') },
      h('ul', { class: 'rule-list' }, ahead ? other : null, ruled.map((g, i) => ruleRow(g, i, all)), auto.map((g) => autoRow(g, all)), ahead ? null : other),
      addRow(all ? out : null),
      bare ? null : h(Cells, { lanes: !other ? lanes.groups : ahead ? out.first : out.last, lit: st.lit, onLit: (lit) => st.set({ lit }) })));
}

/** The answer in one figure: how many runs no project wants, or that every one has found its own; and by whose rules. */
function projectsLead(runs, all, { ruled, auto, left }) {
  const open = sum(left, (g) => g.n), mine = sum(ruled, (g) => g.n), byName = sum(auto, (g) => g.n), idle = all ? ruled.filter((g) => !g.n && g.begin.length).length : 0, days = spanText();
  if (all === null) return h('div', { class: 'lead' }, h('b', { class: 'big is-word' }, runs ? '还没有取到任务' : '正在读历史'));
  const said = !all ? '个任务' : open ? '个还没分到项目' : !ruled.length ? '个任务，都按名字自动分好了' : !byName ? '个任务，都按我的规则分好了' : '个任务，都分到了项目里';
  const fact = (key, n, text) => n ? h('div', { key, class: 'fact' }, h('b', { class: 'num' }, num(n)), h('span', null, text)) : null;
  return h('div', { class: 'lead' }, h('b', { class: classes('big num', !all && 'is-nil') }, num(open || all)), h('div', { class: 'lead-cap' }, h('small', null, open ? `${days}的 ${num(all)} 个任务里` : days), said),
    open || (mine && byName) ? [fact('mine', mine, '按我定的规则'), fact('auto', byName, '按名字自动分的')] : null, fact('idle', idle, '个项目没分到任务'));
}

/** The way to one more project, in the place where it will stand, and beside it what the cells are. */
const addRow = (out) => h('div', { class: 'rule is-key' }, h('button', { type: 'button', class: 'rule-add', onclick: () => addRule() }, icon('plus'), h('span', null, '加一个项目')),
  out ? h('p', { class: 'rule-key' }, h('span', { class: 'if-cells' }, '一格是一个任务'), h('span', { class: 'if-solid' }, '越长任务越多'),
    h('span', { key: 'run' }, h('span', { class: 'rule-hues' }, (out.running.length ? out.running : [{ id: 'none', slot: null }]).map((g) => h('i', { key: g.id, style: paint(g) }))), '在跑', h('b', { class: 'tab' }, num(out.count.run))),
    [['wait', '在排队'], ['past', '跑过，越早越淡']].map(([id, name]) => h('span', { key: id }, h('i', { class: 'is-' + id }), name, h('b', { class: 'tab' }, num(out.count[id]))))) : null);

const paint = (g) => ({ '--c': isNum(g.slot) ? `var(--p${g.slot})` : 'var(--px)' });
const well = (...inside) => h('div', { class: 'rule-well' }, inside);
/** How many runs that are; it leads to them, once the backend knows the project. */
function tally(g, all, to) {
  const part = g.n / all * 100, n = [h('b', { class: classes('num tab', !g.n && 'is-nil') }, all === null ? null : num(g.n)), h('small', { class: 'tab' }, !g.n ? '' : part < 1 ? '不到 1%' : pctText(part, 0))];
  return to && g.n ? h('a', { class: 'rule-n', href: hashFor('jobs', { project: to }), 'aria-label': `${g.name}的 ${num(g.n)} 个任务` }, n) : h('span', { class: 'rule-n' }, n);
}

/** What is wrong with rule `i`, and where in its lane: the backend counts the rules, here the message stands beside its own. */
function wrongAt(i) {
  const bad = problem('projects') || '', m = /^项目 (\d+) ?的?/.exec(bad), nameOf = (n) => (value('projects').filter(begun)[n - 1] || {}).name;
  if (!m || value('projects').filter(begun)[m[1] - 1] !== value('projects')[i]) return null;
  return { part: /^.{0,9}颜色/.test(bad) ? 'colour' : /开头/.test(bad) ? 'begin' : 'name', text: bad.slice(m[0].length).replace(/项目 (\d+) ?/, (t, n) => nameOf(n) ? `“${nameOf(n)}”` : t) };
}

function ruleRow(g, i, all) {
  const r = g.rule, { key } = r, name = r.name || '新项目', wrong = wrongAt(i), odd = (part) => wrong && wrong.part === part ? 'true' : null;
  return h('li', { key, class: 'rule', style: paint(g) },
    h('button', { type: 'button', class: 'rule-dot', 'aria-label': `${name}的颜色`, 'aria-invalid': odd('colour'), title: '换颜色', onclick: (e) => togglePop('slot-' + key, e.currentTarget, () => palette(key), { label: '颜色' }) }),
    h('div', { class: 'rule-what' },
      h('span', { class: 'set-field rule-name' }, h('input', { id: 'name-' + key, type: 'text', 'aria-label': '项目的名字', 'aria-invalid': odd('name'), maxlength: 24, autocomplete: 'off', spellcheck: 'false', value: r.name, placeholder: '项目的名字', oninput: (e) => setRule(key, { name: e.target.value }) })),
      tokens({ id: fieldOf(key), label: `${name}的任务名开头`, before: '任务名开头是', list: r.prefixes, split: /[\s,，、]+/, hint: r.prefixes.length ? '+' : '比如 agent-', bad: { 'aria-invalid': odd('begin') }, onList: (prefixes) => setRule(key, { prefixes }) })),
    tally(g, all, r.id), well(all !== null && (!g.n || g.slot === null) ? nothing(g) : null), names(g), moreButton('rule-' + key, () => ruleMenu(g), { label: name + '：更多' }),
    wrong ? h('p', { class: 'set-wrong', role: 'alert' }, icon('critical'), h('span', null, wrong.text)) : null);
}

function ruleMenu(g) {
  const others = groups.out.ruled.filter((o) => o !== g && o.rule.name);
  return [others.length && g.rule.prefixes.length ? { title: '并入' } : null, ...(g.rule.prefixes.length ? others.map((o) => ({ text: o.name, icon: 'right', run: () => join(o.rule.key, g.rule.prefixes, g.rule.key) })) : []), others.length && g.rule.prefixes.length ? 'line' : null,
    { text: '去掉', icon: 'bin', run: () => setRules(value('projects').filter((x) => keyOf(x) !== g.rule.key)) }];
}

/** A group nobody has asked for: it can be made a project of its own, or go to one there is. */
function autoRow(g, all) {
  const { ruled } = groups.out;
  return h('li', { key: 'auto-' + g.id, class: 'rule is-auto', style: paint(g) }, h('i', { class: 'rule-dot' }),
    h('div', { class: 'rule-what' }, h('b', { class: 'rule-name' }, g.name), h('div', { class: 'rule-by' }, h('span', null, '按名字自动分的'), button('设成项目', () => toRule(g), { icon: 'plus', hint: '可以改名、换颜色，任务少了也不会散掉' }))),
    tally(g, all, g.id), well(), names(g),
    ruled.length ? moreButton('auto-' + g.id, () => [{ title: '归到' }, ...ruled.map((o) => ({ text: o.name || '新项目', icon: 'right', run: () => join(o.rule.key, beginningsOf(g)) }))], { label: g.name + '：更多' }) : null);
}

/** What no project wants, by how the names begin: one click makes a project of them. */
function restRow(g, left, all) {
  const shown = st.all ? left : left.slice(0, MOST), more = left.slice(shown.length), open = sum(left, (x) => x.n);
  return h('li', { key: 'other', class: 'rule is-rest', style: paint(g) }, h('i', { class: 'rule-dot' }),
    h('div', { class: 'rule-what' }, h('b', { class: 'rule-name' }, '其他'), h('small', null, !g.n ? '都分到了项目里' : !open ? '这些项目没有颜色了' : g.n > open ? '没分到的，和没有颜色的项目' : '还没分到项目的')),
    tally(g, all, 'other'), well(), h('div', { class: 'rule-names' }),
    left.length ? h('div', { class: 'rule-left' }, h('span', null, '设成项目'), shown.map((x) => leftover(x)), more.length || st.all ? button(st.all ? '收起' : `另外 ${num(more.length)} 种`, () => st.set({ all: !st.all }), { quiet: true }) : null) : null);
}

const beginOf = (x) => x.made ? '没有名字' : x.id ? beginningsOf(x).join(' ') : '别的文字开头';
function leftover(x) {
  const lit = (on) => () => st.set({ lit: on ? x.id : null }), inside = [h('span', { class: x.made || !x.id ? null : 'mono' }, beginOf(x)), h('small', { class: 'tab' }, num(x.n))];
  return x.id ? h('button', { key: x.id, type: 'button', class: classes('btn', st.lit === x.id && 'is-lit'), title: `把 ${beginOf(x)} 开头的设成一个项目`, onclick: () => toRule(x), onpointerenter: lit(true), onpointerleave: lit(false), onfocus: lit(true), onblur: lit(false) }, icon('plus'), inside)
    : h('span', { key: 'odd', class: 'rule-odd', title: '项目只认字母、数字和 . _ - 的开头' }, inside);
}

/** Three of the names: one for every beginning, and names of different make, which say more than node-1, node-2, node-3. */
function picked(g, begin) {
  if (!g.picked) {
    const makes = new Map(), first = begin.map((p) => g.names.find((x) => longestOf(begin, x) === p.length && x.low.startsWith(p)));
    for (const x of g.names) { const like = x.name.replace(/\d+/g, '0'); if (!makes.has(like)) makes.set(like, x); }
    g.picked = [...new Set([...first.filter(Boolean), ...makes.values(), ...g.names.slice(0, 3)])].slice(0, 3);
  }
  return g.picked;
}

/** Some of the names in a group, with the beginning it goes by; and how many went to a project with a longer one. */
function names(g) {
  const begin = (g.begin || beginningsOf(g)).map((p) => p.toLowerCase());
  return h('div', { class: 'rule-names' }, picked(g, begin).slice(0, g.lost ? 2 : 3).map((x) => { const own = longestOf(begin, x); return h('p', { key: x.name }, h('b', null, x.name.slice(0, own)), longName(x.name.slice(own))); }),
    g.n && g.lost ? h('p', { key: 'lost', class: 'is-said' }, `另有 ${num(g.lost)} 个归${takers(g)}`) : null);
}
/** Who has them: “评测”, or “评测”和“长上下文”. */
const takers = (g) => listed([...g.to].sort((a, b) => b[1] - a[1]).map(([to]) => `“${to.name || '新项目'}”`), 2);

/** Why a rule catches nothing: {why, open: whether other beginnings may have been meant}. */
function whyNone(g) {
  const { ruled } = groups.out, twin = g.begin.length && ruled.slice(0, ruled.indexOf(g)).find((o) => g.begin.every((p) => o.begin.includes(p)));
  if (g.n) return { why: '八种颜色用完了，在别的页面算作其他' };
  if (twin) return { why: `${g.begin.join('、')} 已经是“${twin.name || '新项目'}”的开头` };
  if (g.lost) return { why: `这样开头的 ${num(g.lost)} 个都归${takers(g)}${g.even ? '' : '，那里的开头更长'}` };
  return { why: g.begin.length ? `${spanText()}没有这样开头的任务` : '写上任务名的开头，对上的任务就会过来', open: true };
}

/** The same in its basin, and the beginnings nobody has asked for: with a new rule, and with the first of those that may have missed something. */
function nothing(g) {
  const { why, open } = whyNone(g), first = groups.out.ruled.find((o) => o.begin.length && whyNone(o).open), free = open && (!g.begin.length || g === first) ? [...groups.out.auto, ...groups.out.left.filter((x) => x.id && !x.made)].sort((a, b) => b.n - a.n).slice(0, 3) : NONE;
  return h('div', { class: 'rule-eg' }, h('p', null, why + (free.length ? g.begin.length ? '，是不是漏了' : '，比如' : '')),
    free.map((x) => h('button', { key: x.id, type: 'button', class: 'btn', title: `${beginOf(x)} 开头的也归到“${g.name || '新项目'}”`, onclick: () => join(g.rule.key, beginningsOf(x)) }, icon('plus'), h('span', { class: 'mono' }, beginOf(x)), h('small', { class: 'tab' }, num(x.n)))));
}

/* The eight colours. One that another project has is swapped with it. */
const COLOURS = ['蓝', '橄榄', '绿', '紫', '青', '棕', '靛', '藏青'];
function palette(key) {
  const { ruled, auto } = groups.out, me = ruled.find((g) => g.rule.key === key);
  if (!me) return empty('这个项目已经去掉了');
  const choose = (s, by) => setRules(value('projects').map((r) => keyOf(r) === key ? Object.assign({}, r, { slot: s }) : by && by.rule && keyOf(r) === by.rule.key ? Object.assign({}, r, { slot: me.slot }) : r));
  return h('div', { class: 'rule-colours', role: 'radiogroup', 'aria-label': '颜色' }, COLOURS.map((name, s) => {
    const by = [...ruled, ...auto].find((g) => g.slot === s && g !== me), on = me.slot === s;
    return h('button', { key: s, type: 'button', role: 'radio', 'aria-checked': String(on), 'aria-label': by ? `${name}，和${by.name}换` : name, title: by ? `和“${by.name}”换` : null, style: { '--c': `var(--p${s})` }, onclick: () => choose(s, by) },
      h('i', { class: 'rule-dot' }, on ? icon('tick') : null), h('span', null, by ? by.name : on && me.name || name));
  }));
}

/* ------------------------------------------------------ every run as a cell in its lane */

/* One canvas lies over all basins, so that a cell can go from one to another when a rule takes it: h(Cells, {lanes, lit, onLit}).
 * The lanes are the basins (.rule-well) from the top: {id, slot, blocks: [{id, runs}]}. */
const Cells = island({ create: field });

const EDGE = 4, TALL = 90;                        // from the rim of a basin to its cells, and how high a basin can become, in pixels of a normal window
/** How many columns the longest lane has in so many rows. */
const longest = (lanes, rows) => Math.max(1, ...lanes.map((l) => sum(l.blocks, (b) => Math.ceil(b.runs.length / rows)) + l.blocks.length - 1));

/** The largest cells with which the longest lane is still inside its basin, in as few rows as can be. In whole pixels of the
 * screen, else the pattern of so many small cells would show stripes. Very small ones are drawn without a gap, and as high as
 * the basin lets them be. */
function fit(lanes, W, H, dot) {
  const whole = (v) => Math.floor(v / dot + 1e-6);
  let rows = Math.max(2, whole(H)), size = 0;                    // in pixels of the screen
  for (let r = 2; whole(H / r) > size; r++) { const n = whole(Math.min(H / r, W / longest(lanes, r))); if (n > size) { size = n; rows = r; } }
  size = size || 1;
  const w = size * dot, gap = size < 3 ? 0 : Math.max(1, Math.round(size * .15)) * dot;
  return { rows, w, h: size < 3 ? Math.max(1, whole(H / rows)) * dot : w, gap, dot };
}

/** Where the look of the cells changes along a block: {look: a day, 'run' or 'wait', from, to}. */
function looks(b, t0) {
  if (!b.looks) {
    b.looks = [];
    b.runs.forEach((r, i) => {
      const look = isQueued(r) ? 'wait' : isActive(r) ? 'run' : clamp(Math.floor((r.created - t0) / DAY), 0, DAYS - 1), last = b.looks[b.looks.length - 1];
      if (last && last.look === look) last.to = i + 1; else b.looks.push({ look, from: i, to: i + 1 });
    });
  }
  return b.looks;
}

function field(host, first) {
  const box = host.parentNode, keyAt = (r) => r.key || r.name + ':' + r.uid;
  let p = first, plan = null, wells = [], places = new Map(), was = null, k = 1, stop = () => {}, over = null, seen = '';
  host.className = 'rule-cells';
  const cv = canvas(host, (ctx) => { lay(); draw(ctx); });

  /** Measure the basins and give every run its place in its lane: [number of the lane, x, y]. With very many runs the basins
   * become higher, so that a run is still a cell of its own; where that is not enough either, the key says so. */
  function lay() {
    const dot = 1 / Math.min(3, window.devicePixelRatio || 1), whole = (v) => Math.round(v / dot) * dot, edge = whole(EDGE * unit());
    const all = [...box.querySelectorAll('.rule-well')], W = Math.min(...all.map((el) => el.getBoundingClientRect().width)) - 2 * edge;
    if (all.length !== p.lanes.length || !(W > 0 && W < Infinity)) return;
    const tall = (rows) => rows * 3 * dot + 2 * edge;
    let rows = 2;
    while (longest(p.lanes, rows) * 3 * dot > W && tall(rows) <= TALL * unit()) rows++;
    box.style.setProperty('--tall', (tall(rows) <= TALL * unit() ? tall(rows) : 0) + 'px');
    const o = host.getBoundingClientRect();
    wells = all.map((el) => { const b = el.getBoundingClientRect(); return { el, x: whole(b.left - o.left), y: whole(b.top - o.top), w: b.width, h: b.height }; });
    const H = Math.min(...wells.map((w) => w.h)) - 2 * edge, as = [W, H, dot].join();
    if (as === seen && plan && plan.lanes === p.lanes) return;
    seen = as;
    plan = Object.assign(fit(p.lanes, W, H, dot), { lanes: p.lanes, edge, at: new Map() });
    box.classList.toggle('is-solid', !plan.gap);
    places = new Map();
    p.lanes.forEach((l, i) => {
      let col = 0;
      for (const b of l.blocks) {
        plan.at.set(b, col);
        b.runs.forEach((r, n) => places.set(keyAt(r), [i, edge + (col + Math.floor(n / plan.rows)) * plan.w, n % plan.rows * plan.h]));
        col += Math.ceil(b.runs.length / plan.rows) + 1;
      }
    });
  }

  /** The upper left corner of the cells of a lane: they stand in the middle of its height. */
  const top = (w) => w.y + Math.round((w.h - plan.rows * plan.h + plan.gap) / 2) + (plan.w < 9 ? 1 : 0);
  /** Where a cell is now: on its way from the lane it was in, while the rules are being changed. */
  function at(key) {
    const [i, x, y] = places.get(key), w = wells[i], X = w.x + x, Y = top(w) + y, old = k < 1 && was.get(key);
    if (!old) return [X, Y];
    const [ox, oy] = old.lane === p.lanes[i].id ? [w.x + old.x, top(w) + old.y] : [old.X, old.Y];
    return [ox + (X - ox) * k, oy + (Y - oy) * k];
  }

  function draw(ctx) {
    if (!plan || plan.lanes !== p.lanes) return;
    const t0 = now() - DAYS * DAY, age = ramp('--m', 4);
    p.lanes.forEach((l, i) => {
      const color = tone(isNum(l.slot) ? '--p' + l.slot : '--px');
      for (const b of l.blocks) {
        ctx.globalAlpha = p.lit !== null && l.id === 'other' && p.lit !== b.id ? .3 : 1;
        for (const { look, from, to } of looks(b, t0)) cells(ctx, b, from, to, look, isNum(look) ? age(.26 + .5 * look / (DAYS - 1)) : color);
      }
      ctx.globalAlpha = 1;
      const long = sum(l.blocks, (b) => Math.ceil(b.runs.length / plan.rows)) + l.blocks.length - 1;
      ctx.fillStyle = color;
      if (long > 0 && isNum(l.slot)) ctx.fillRect(wells[i].x + plan.edge, wells[i].y + 1, long * plan.w - plan.gap, 2);
    });
    if (!over || !places.has(over)) return;
    const [x, y] = at(over);
    ctx.strokeStyle = tone('--ink');
    ctx.lineWidth = 2;
    ctx.strokeRect(x - 1.5, y - 1.5, plan.w - plan.gap + 3, plan.h - plan.gap + 3);
  }

  function cells(ctx, b, from, to, look, color) {
    const w = plan.w - plan.gap, h = plan.h - plan.gap, large = w >= 9, line = large ? 1.25 : plan.dot;
    ctx.fillStyle = ctx.strokeStyle = color;
    ctx.lineWidth = line;
    ctx.beginPath();
    if (look === 'wait' && w < 3 * plan.dot && k === 1) around(ctx, b, from, to);
    else for (let n = from; n < to; n++) {
      const [x, y] = at(keyAt(b.runs[n]));
      if (large) (look === 'wait' ? outline : tile)(ctx, x, y, w, h, color);
      else if (look === 'wait') ctx.rect(x + line / 2, y + line / 2, Math.max(line, w - line), Math.max(line, h - line));
      else ctx.rect(x, y, w, h);
    }
    if (!large) ctx[look === 'wait' ? 'stroke' : 'fill']();
  }

  /** What waits is an outline: cells too small for one of their own have it together. */
  function around(ctx, b, from, to) {
    const { rows, w, h, gap, dot } = plan, [i, x] = places.get(keyAt(b.runs[0])), X = wells[i].x + x, Y = top(wells[i]), c0 = Math.floor(from / rows), c1 = Math.floor((to - 1) / rows), r0 = from % rows, r1 = (to - 1) % rows + 1;
    const left = (c) => X + c * w + dot / 2, right = (c) => X + c * w - gap - dot / 2, high = (r) => Y + r * h + dot / 2, low = (r) => Y + r * h - gap - dot / 2;
    const path = c0 === c1 ? [[left(c0), high(r0)], [right(c0 + 1), high(r0)], [right(c0 + 1), low(r1)], [left(c0), low(r1)]]
      : [[left(c0), high(r0)], [left(c0 + 1), high(r0)], [left(c0 + 1), high(0)], [right(c1 + 1), high(0)], [right(c1 + 1), low(r1)], [right(c1), low(r1)], [right(c1), low(rows)], [left(c0), low(rows)]];
    path.forEach(([px, py], n) => ctx[n ? 'lineTo' : 'moveTo'](px, py));
    ctx.closePath();
  }

  /** What is at a point: {lane, block, run}. */
  function hit(x, y) {
    const i = plan && plan.lanes === p.lanes ? wells.findIndex((w) => x >= w.x && x < w.x + w.w && y >= w.y && y < w.y + w.h) : -1;
    if (i < 0) return null;
    const lane = p.lanes[i], col = Math.floor((x - wells[i].x - plan.edge) / plan.w), row = Math.floor((y - top(wells[i])) / plan.h);
    const block = row >= 0 && row < plan.rows ? lane.blocks.find((b) => col >= plan.at.get(b) && col < plan.at.get(b) + Math.ceil(b.runs.length / plan.rows)) : null;
    return { lane, block, run: block && block.runs[(col - plan.at.get(block)) * plan.rows + row] };
  }
  function show(to, x, y) {
    const run = to && to.run, key = run ? keyAt(run) : null;
    if (key !== over) { over = key; box.classList.toggle('is-over', !!key); cv.repaint(); }
    p.onLit(to && to.lane.id === 'other' && to.block ? to.block.id : null);
    if (run) showTip(host, x, y, { title: titleOf(run), at: run.created, note: `${when(run.created)} 交，${stateText(run)}`, foot: '点开看这次运行' });
    else hideTip(host);
  }
  pointer(box, { move: (x, y, e) => { if (!e.target.closest('button, a, input')) show(hit(x, y), e.clientX, e.clientY); else if (over) show(null); }, leave: () => show(null),
    click: (x, y, e) => { const to = e.target.closest('.rule-well') && hit(x, y); if (to && to.run) openRun(to.run, host); } });

  return {
    update(next) {
      const old = next.lanes === p.lanes || !plan ? null : new Map([...places.keys()].map((key) => { const [i, x, y] = places.get(key), [X, Y] = at(key); return [key, { lane: p.lanes[i].id, x, y, X, Y }]; }));
      p = next;
      if (old) { was = old; stop(); k = 0; lay(); stop = animate(420, (v) => { k = v; cv.repaint(); }); }
      cv.repaint();
    },
    destroy() { stop(); hideTip(host); cv.destroy(); },
  };
}
