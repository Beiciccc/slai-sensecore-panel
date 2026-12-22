/* 大屏: for a television in the lab or a second monitor, read from five metres by people who pass by.
 *
 * One picture leads (charts/pulse.js): the last day, the cards in use now and what waits, a channel for every project. Three
 * scenes, 现在, 过去一天 and 接下来, each give the room to one part of it and put the figure of that part above it. Beside the figure
 * stands what one asks a screen on the wall: how long a card takes to come now, and where the next job goes. */

import { classes, el, h, island, memo } from '../core/dom.js';
import { local } from '../core/app.js';
import { state } from '../core/data.js';
import { average, byProject, cards, cardsAt, lately, slices, STATES } from '../core/cards.js';
import { clamp, clock, isNum, join, midnight, now, num, spanMin, spanParts, spanSec, sum, when } from '../core/format.js';
import { bind } from '../core/keys.js';
import { bySlot, clusterShort, project } from '../core/names.js';
import { pref, setPref } from '../core/prefs.js';
import { ahead, asked, forecast, supply } from '../core/queue.js';
import { leave, route, setArgs } from '../core/router.js';
import { endOf, keyOf, present, runByKey, titleOf } from '../core/runs.js';
import { fetched, status } from '../core/status.js';
import { isDark, nextTheme } from '../core/theme.js';
import { wavesOf, waveTip } from '../core/waves.js';
import { animate, calm, dayLabel, wide } from '../charts/core.js';
import { Pulse } from '../charts/pulse.js';
import { swatch } from '../parts/bits.js';
import { cardTip, lostTip, requestTip, tipFigures, tipHead } from '../parts/cards.js';
import { seg } from '../parts/controls.js';
import { icon } from '../parts/icons.js';
import { mood } from '../parts/mood.js';
import { clusters, due, FEW, happened, nextOf, queued, runsOf, saidOf, told, trouble, waits, working } from './mini.js';

const HOUR = 3600, DAY = 86400;
const HANDFUL = 18;                                                                  // so many cards can be read one by one
const SCENES = [['now', '现在'], ['day', '过去一天'], ['next', '接下来']];
const st = local('board', { awake: false, loss: 0 });

const here = () => route.page === 'board';
const scene = () => SCENES.some((s) => s[0] === route.args.scene) ? route.args.scene : 'now';
const show = (id) => setArgs({ scene: id === 'now' ? null : id }, true);
/* Choosing a scene by hand ends the turning. */
const choose = (id) => { if (pref('board_turns', true)) setPref('board_turns', false); show(id); };
const beside = (d) => { const at = SCENES.findIndex((s) => s[0] === scene()); return SCENES[(at + d + SCENES.length) % SCENES.length][0]; };

const keys = { when: here, group: '大屏' };
bind('ArrowRight', () => choose(beside(1)), Object.assign({ text: '换一幕' }, keys));
bind('ArrowLeft', () => choose(beside(-1)), Object.assign({ text: '换一幕' }, keys));
SCENES.forEach(([id], i) => bind(String(i + 1), () => choose(id), Object.assign({ text: '换一幕' }, keys)));

/* -------------------------------------------------------------------- the data */

/* Everything the picture needs, worked out once for each new answer. */
function world() {
  const s = state.snap, m = s.summary.mine, few = m.running_gpus <= HANDFUL, c = cards(few ? 24 : 6), runs = lately(), unread = !runs.data && !!runs.error, f = forecast();
  const t = Math.floor(now() / 60) * 60;
  return Object.assign({ m, c, runs, few, waits: (!runs.data && !runs.error) || (c.pending && !c.n) }, memo('board', [s, c.list, c.blind, runs.data, unread, f.data, f.pending, t], () => {
    const queue = due(f), stands = queue.length <= FEW ? queue : byProject(queue).flatMap((g) => inTurn(g.cards, f.eta)), rows = runsOf(runs.data), lost = lostOf(rows);
    const layers = layersOf({ c, queue: stands, rows, lost, t, few }), from = s.sources.jobs_recent.coverage_from, span = isNum(from) ? clamp(t - from, HOUR / 2, DAY) : DAY, waves = runs.data ? wavesOf(runs.data.waves).filter((w) => w.t >= t - span) : [];
    // Without the history the picture begins where the snapshot's own runs do: what was over before that is not known.
    const seen = unread ? clamp(t - present(s, 24).from, HOUR, span) : span;
    return { t, span, seen, near: few && m.running_gpus ? Math.min(seen, 6 * HOUR) : seen, queue, next: nextOf(queue, f), layers, was: cardsAt(runs.data, now() - HOUR), news: happened(rows, waves, 3), waves, peak: runs.data ? peakOf(layers, t) : null,
      card: new Map(c.list.map((x) => [x.key, x])), gone: new Map(lost.map((x) => [x.key, x])), request: new Map(stands.map((q) => [q.key, q])), run: new Map(rows.map((r) => [keyOf(r), r])) };
  }));
}

/* The cards that were taken within the last hour. The snapshot knows of one a moment before the history does. */
const lostOf = (rows) => rows.filter((r) => r.reclaimed && endOf(r) > now() - HOUR).sort((a, b) => endOf(b) - endOf(a))
  .flatMap((r) => Array.from({ length: Math.max(1, r.gpus) }, (_, k) => ({ key: keyOf(r) + '#' + k, run: keyOf(r), title: titleOf(r), project: r.project, cluster: r.cluster, ended: endOf(r), of: r })));

/* A layer for every project with cards, requests, or runs in the last day. What runs is taken from the cards, so that every
 * thread that is not over ends at its cells. */
function layersOf({ c, queue, rows, lost, t, few }) {
  const live = new Set(c.list.map((x) => x.run)), at = new Map(), over = rows.filter((r) => isNum(r.started) && !live.has(keyOf(r)));
  const layer = (g) => { if (!at.has(g.id)) at.set(g.id, Object.assign({}, g, { cards: [], queue: [], over: [], lost: [] })); return at.get(g.id); };
  for (const g of byProject(c.list, queue)) Object.assign(layer(g), { cards: g.cards, queue: g.queue });
  for (const g of byProject(over)) layer(g).over = g.cards;
  for (const g of byProject(lost)) layer(g).lost = g.cards;
  return [...at.values()].sort(bySlot).map((g) => layerOf(g, c, t, few));
}

/* When the outlines stand. A few requests stand at their own time. Many of them race: some start long before that, and nobody knows which.
 * They stand where so many cards of the project will probably have started, so that as many are left of a moment as are expected by then.
 * `nth`: which of them it is, the first of its cards counts, 0 where it is the only one. */
function inTurn(list, eta) {
  const s = supply(list.filter((q) => !q.starting), eta);
  let before = 0;
  return list.map((q) => {
    if (!s || !q.cards || q.starting || !isNum(q.at)) return q;
    const minutes = s.after((before + q.cards / 2) / s.known), nth = s.known > q.cards ? before + 1 : 0;
    before += q.cards;
    return Object.assign({}, q, { nth, at: minutes === null ? null : now() + minutes * 60 });
  });
}

function layerOf(g, c, t, few) {
  const own = g.cards.slice().sort((a, b) => a.started - b.started || (a.run < b.run ? -1 : a.run > b.run ? 1 : a.gpu - b.gpu)), running = new Map(), util = average(own, (x) => x.util);
  for (const x of own) { if (!running.has(x.run)) running.set(x.run, { key: x.run, name: x.title, from: x.started, to: null, gpus: 0, end: null }); running.get(x.run).gpus++; }
  return {
    id: g.id, name: g.name, color: g.color, figure: num(own.length), note: isNum(util) ? num(util) + '%' : '',
    threads: [...running.values(), ...g.over.map((r) => ({ key: keyOf(r), name: titleOf(r), from: r.started, to: Math.min(t, endOf(r) ?? t), gpus: Math.max(1, r.gpus), cards: r.gpus || 0, end: r.reclaimed ? 'taken' : r.phase === 'failed' ? 'failed' : null }))],
    cards: own.map((x) => Object.assign({ key: x.key, run: x.run, name: x.title, v: c.shade(x), state: c.blind ? 'ok' : x.state, course: few && !c.blind ? { from: c.from, step: c.step, v: x.hist.util.map((v) => isNum(v) ? v / 100 : null) } : null }, saidOf(x, c.blind))),
    lost: g.lost.map((x) => ({ key: x.key, run: x.run, name: x.title })),
    queue: g.queue.map((q) => ({ key: q.key, name: q.title, gpus: q.gpus, at: q.at })),
  };
}

/* The most cards at once in the last day, and when. A run without a whole card has a thread, and counts for none. */
function peakOf(layers, t) {
  const steps = layers.flatMap((l) => l.threads.flatMap((r) => [[Math.max(r.from, t - DAY), r.cards ?? r.gpus], [r.to ?? t, -(r.cards ?? r.gpus)]])).sort((a, b) => a[0] - b[0] || b[1] - a[1]);
  let n = 0, best = { n: 0, t };
  for (const [at, d] of steps) { n += d; if (n > best.n) best = { n, t: at }; }
  return best;
}

/* -------------------------------------------------------------------- the page */

export function view() {
  const d = world(), at = scene(), late = trouble(), none = unknown(), bare = !none && !d.waits && !d.layers.length;
  return h('div', { key: 'bd', class: classes('bd', st.awake && 'is-awake', late && 'is-late', none && 'is-mute', bare && 'is-bare') },
    st.loss ? h('div', { key: 'loss' + st.loss, class: 'bd-loss', onanimationend: () => st.set({ loss: 0 }) }) : null,
    h('div', { class: 'bd-in' },
      h('div', { class: 'bd-top', 'data-drag': true }, none ? h('div', { class: 'bd-mute' }, h('b', null, none), late ? h('p', null, late.why) : null) : heroes(d, at, late), none || bare ? null : sky(d.c.list), side(d, at, none ? null : late)),
      none ? null : bare ? places(d.c.list) : picture(d, at)),
    controls(at), h(Life, { key: 'life', turns: pref('board_turns', true), scene: at, day: d.layers.length > 0, next: d.queue.length > 0 }));
}

/* Why there is no figure: nothing has been read yet, which is not the same as 0, or nobody knows which cards are mine. */
const unknown = () => !fetched('jobs_active') ? status().text : state.snap.config.user_name ? null : '没有填账号';

/* What each scene leads with: a count, or how long something still is, what that is, and a remark. */
const LEADS = {
  now: ({ m, was, layers }, late) => ({ value: m.running_gpus, unit: '张我的卡在用', note: late ? null : !m.running_gpus && slices().length ? `有 ${num(sum(slices(), (x) => x.parts))} 份 MIG 在跑` : !layers.length ? '过去一天没有跑过任务' : !isNum(was) ? null : was === m.running_gpus ? '和 1 小时前一样' : `1 小时前 ${num(was)} 张` }),
  day({ m, span, t }) {
    const s = state.snap, before = s.deltas && s.deltas.gpu_hours_24h_prev, whole = span > DAY - 600, more = whole && isNum(before) && before > 0 ? (m.gpu_hours_24h / before - 1) * 100 : null;
    return { value: m.gpu_hours_24h, unit: whole ? '过去一天的卡时' : join(when(t - span), '以来的卡时'), note: more === null ? null : Math.abs(more) < 5 ? '和前 24 小时差不多' : `比前 24 小时${more > 0 ? '多' : '少'} ${num(Math.abs(more))}%` };
  },
  next({ queue, next, t }) {
    const begins = queue.filter((q) => q.starting), [n, word] = waits(begins.length ? begins : queue);
    // Those that are starting wait as well, on every page.
    if (begins.length) return { value: n, unit: word.replace('在排队', '正在启动').replace(/^正/, '张正'), note: begins.length < queue.length ? '一共 ' + queued(queue) : null };
    if (!next) return { value: n, unit: word === '在排队' ? '张在排队' : word, note: queue.length ? '什么时候开跑说不准' : null };
    const [text, of] = spanParts(Math.max(1, (next.at - t) / 60)), { text: count, slices } = asked(next.one ? [next.one] : []), what = count + (slices ? ' ' : '') + '开跑', whose = next.one && `后，${join(project(next.one.project).name, '的')} ${what}`;
    return { text, of, unit: !whose ? '后，第一张开跑' : wide(whose, 4.4) < 53 ? whose : '后，' + what, note: `${join('约', when(next.at))}，${queued(queue)}` };
  },
};

/* The width of a figure in its own size. */
const widthOf = (text) => [...text].reduce((n, ch) => n + (ch === '.' || ch === ',' ? 0.34 : ch === '1' ? 0.5 : 0.71), 0);

function heroes(d, at, late) {
  return h('div', { class: 'bd-heroes' }, SCENES.map(([id]) => {
    const { value, text, of, unit, note } = LEADS[id](d, late), on = id === at, n = widthOf(text || num(value)) + (of ? 0.14 + 0.42 * of.length : 0);
    return h('div', { key: id, class: classes('bd-hero', on && 'is-on'), 'aria-hidden': on ? null : 'true' },
      h('div', { class: classes('bd-figure', !text && num(value).includes(',') && 'has-comma') }, h('p', { style: { '--n': n.toFixed(2) } }, text ? h('b', { class: 'num' }, text) : h(Count, { class: 'num', value }), of ? h('span', null, of) : null)),
      h('p', { class: 'bd-cap' }, h('b', null, unit), note ? h('span', null, note) : null));
  }));
}

/* ------------------------------------------------------------- the clusters */

const waiting = (x) => x.wait ? h('span', { class: 'bd-wait' }, x.wait[0] + ' ', h('b', null, spanMin(x.wait[1]))) : null;

/* Two of them have a plate each: how it is there and how long a card takes to come, and which jobs belong there. An advice whose condition has no
 * room is none. Of more there is a line each. One of which nothing is known has none. */
function sky(list) {
  const shown = (clusters(list, 5) || []).filter((x) => x.c.mood || x.wait || x.why), lines = shown.length > 2;
  return h('div', { class: classes('bd-sky', 'has-' + shown.length) }, shown.map((x) => {
    const say = lines ? null : x.best && wide(x.best.say, 3.6) < 69 ? x.best.say : x.why || x.usual;
    return h('section', { key: x.c.name, class: 'panel bd-plate', title: x.name },
      h('div', null, x.c.mood ? mood(x.c, null, true) : null, h('span', { class: classes('bd-name', !x.c.mood && 'is-first') }, clusterShort(x.name)), waiting(x)),
      say ? h('p', { class: say === (x.best || {}).say ? 'is-advice' : null }, say) : null);
  }));
}

/* Nothing runs, waits, or did so in the last day. Then the clusters are what there is to say: how long one waits there, and where to go. */
function places(list) {
  return h('div', { key: 'places', class: 'bd-places' }, (clusters(list, 3) || []).map((x) => {
    const [n, of] = x.wait ? spanParts(x.wait[1]) : ['', ''];
    return h('section', { key: x.c.name, class: 'panel bd-place', title: x.name },
      h('p', null, h('b', null, clusterShort(x.name)), x.c.mood ? mood(x.c, null, true) : x.why ? h('span', null, x.why) : null),
      x.wait ? h('div', null, h('span', null, x.wait[0]), h('p', null, h('b', { class: 'num' }, n), h('span', null, of))) : null,
      h('p', { class: 'is-advice' }, x.best ? x.best.say : null));
  }));
}

/* ------------------------------------------------- the clock, and the list under it */

/* The newest events, the day in figures, or what the next hours bring. */
const LISTS = {
  now: ({ news }) => news.map((e) => h('li', { key: e.key, class: 'is-' + e.kind }, told(e, false))),
  day({ m, peak, t }) {
    // A backend that knows how many were taken leaves them out of the failures.
    const taken = m.reclaimed_24h ?? m.maybe_preempted_24h, failed = isNum(m.failed_24h) ? Math.max(0, m.failed_24h - (isNum(m.reclaimed_24h) ? 0 : taken || 0)) : null;
    const row = (key, name, n, unit, more) => isNum(n) ? h('li', { key, class: 'is-' + key }, h('span', { class: 'row-mark' }, key === 'peak' ? null : icon(key)), h('span', null, name), h('b', null, `${num(n)} ${unit}`, more)) : null;
    return [row('done', '跑完', m.finished_24h, '个'), row('taken', '被收回', taken, '个'), row('failed', '失败', failed, '个'), peak && peak.n ? row('peak', '同时最多', peak.n, '张', h('span', null, `（${peak.t < midnight(t) ? '昨天' : clock(peak.t)}）`)) : null];
  },
  next({ queue }) {
    if (queue.length <= FEW) return queue.slice(0, 4).map((q) => h('li', { key: q.key }, swatch(project(q.project).color, true), h('span', null, q.starting ? '启动中' : isNum(q.at) ? join('约', when(q.at)) : '说不准'), h('b', null, project(q.project).name), h('b', null, asked([q]).text)));
    const a = ahead(queue.filter((q) => q.cards).map((q) => ({ key: q.key, cards: q.cards, starting: q.starting }))), dark = sum(queue.filter((q) => !isNum(q.at)), (q) => q.cards);
    return (a && a.steps.length ? [1, 3, 6].map((n) => h('li', { key: n }, h('span', null, `${n} 小时内`), h('b', null, `约 ${num(a.steps[0].at(n * HOUR))} 张`))) : []).concat(dark && a && a.steps.length ? h('li', { key: 'dark' }, h('span', null, '说不准'), h('b', null, num(dark) + ' 张')) : []);
  },
};

function side(d, at, late) {
  const { workspace, user_name: me } = state.snap.config;
  return h('div', { class: 'bd-side' },
    h('div', { class: 'bd-clock' }, h(Clock)),
    h('p', { class: 'bd-whose' }, me ? h('span', null, me) : null, workspace ? h('span', null, workspace) : null),
    late ? h('div', { class: 'bd-late' }, icon('warning'), h('div', null, h('b', null, late.at ? `停在 ${late.at}` : '还没有数据'), h('span', null, late.why)))
      : h('div', { class: 'bd-lists' }, SCENES.map(([id]) => h('ul', { key: id, class: classes('bd-rows is-' + id, d.queue.length <= FEW && 'is-few', id === at && 'is-on'), 'aria-hidden': id === at ? null : 'true' }, unknown() ? null : LISTS[id](d)))));
}

/* -------------------------------------------------------------------- the picture */

function picture(d, at) {
  // Until the first answers are there its plate is empty. A longer history that is still missing does not count.
  if (d.waits) return h('section', { key: 'wait', class: 'panel pulse' });
  return h(Pulse, { key: 'pulse', class: 'panel', label: `${num(d.m.running_gpus)} 张我的卡在用，${queued(d.queue)}`, t: d.t, span: d.seen, near: d.near, layers: d.layers, few: d.queue.length <= FEW, ramp: d.c.ramp, waves: d.waves, scene: at, notes: notes(d, at),
    fate: (key) => { const r = runByKey(key); return r && (r.reclaimed || r.maybe_preempted) ? 'taken' : r && r.phase === 'failed' ? 'failed' : 'done'; },
    onLoss: (n) => { if (n > 2 && !calm()) st.set({ loss: now() }); },
    tip: (kind, key) => tips[kind](d, key) });
}

/* The line above the picture: over the names what is true of all of them, and over the cells what the cards do, so that the parts make up the
 * large figure. Cards that do nothing are said first, and larger. How many wait stands with the outlines. */
function notes({ m, c, runs, waves, queue }, at) {
  const w = working(c.list), n = (value, word) => value ? h('span', null, h('b', null, num(value)), ' ' + word) : null;
  const idle = w.rest ? h('span', { class: 'is-idle' }, icon('warning'), h('b', { class: 'num' }, num(w.rest)), '张没在算') : null, all = c.blind ? average(c.list, (x) => x.age * 60) : w.util, [count, ...rest] = queued(queue).split(' ');
  return {
    day: runs.error ? h('span', { class: 'is-idle' }, icon('warning'), h('span', null, '读不到历史')) : at === 'day' ? waves.length ? h('span', { class: 'is-wave' }, icon('flag'), h('span', null, '回收潮收回我的 ', h('b', null, num(sum(waves, (x) => x.n))), ' 张')) : null
      : isNum(all) ? h('span', null, c.blind ? '平均已跑 ' : '平均利用率 ', h('b', null, c.blind ? spanMin(all) : num(all) + '%')) : null,
    // Beside the day there is only room for one of the two.
    now: at === 'day' ? idle || n(m.running_gpus, '张在用') : at === 'next' ? [n(m.running_gpus, '张在用'), idle] : c.blind ? null : [idle, n(w.ok, STATES.ok), n(w.fresh, STATES.new), n(w.dark, STATES.none)],
    next: at === 'now' && queue.length ? h('span', null, h('b', null, count), rest.join(' ')) : null,
  };
}

const tips = {
  card: (d, key) => d.card.has(key) ? cardTip(d.card.get(key), d.c.step) : null,
  lost: (d, key) => d.gone.has(key) ? lostTip(d.gone.get(key)) : null,
  queue(d, key) {
    const q = d.request.get(key), box = q && requestTip(q, q.f);
    if (box && q.nth && isNum(q.at)) box.appendChild(el('div', { class: 'tip-foot' }, `图上的位置是这个项目第 ${num(q.nth)} ${q.cards > 1 ? `到 ${num(q.nth + q.cards - 1)} ` : ''}张大约开跑的时刻，不一定是它`));
    return box || null;
  },
  wave: (d, key) => { const w = d.waves.find((x) => x.key === key); return w ? waveTip(w, '') : null; },
  thread(d, key) {
    const r = d.run.get(key) || runByKey(key);
    if (!r) return null;
    const p = project(r.project), end = endOf(r);
    return el('div', { class: 'tip-in' }, tipHead(titleOf(r), r.name, p.color),
      el('div', { class: 'tip-note' }, [p.name, clusterShort(r.cluster), `${num(r.gpus)} 张`].join(' · ')),
      tipFigures([['开跑', when(r.started)], isNum(end) ? [{ succeeded: '跑完', stopped: '停掉' }[r.phase] || (r.reclaimed ? '被收回' : '失败'), when(end)] : null, ['跑了', spanSec((end ?? now()) - r.started)]].filter(Boolean)));
  },
};

/* -------------------------------------------------------------------- the controls */

function controls(at) {
  const turns = pref('board_turns', true), dark = isDark(), key = (name, label, run, more) => h('button', Object.assign({ type: 'button', class: 'icon-btn', 'aria-label': label, title: label, onclick: run }, more), icon(name));
  return h('div', { class: 'bd-keys' },
    seg({ label: '哪一幕', value: at, options: SCENES, onChange: choose }),
    key(turns ? 'pause' : 'play', '自己换幕', () => setPref('board_turns', !turns), { 'aria-pressed': String(turns) }),
    h('i'),
    key(dark ? 'sun' : 'moon', dark ? '换成浅色' : '换成深色', nextTheme),
    key('close', '离开大屏', () => leave('overview')));
}

/* -------------------------------------------------------------------- what moves by itself */

/* A figure that counts from its last value to the new one. */
const Count = island({
  tag: 'b',
  create(node, first) {
    let shown = first.value, stop = () => {};
    const write = (v) => { shown = v; node.textContent = num(v); node.classList.toggle('is-nil', !v); };
    write(first.value);
    return {
      update({ value }) {
        if (value === shown) return;
        stop();
        const from = shown;
        // While it counts all digits are equally wide, or it would tremble.
        node.classList.add('tab');
        stop = animate(1600, (k) => write(k === 1 ? value : Math.round(from + (value - from) * k)), () => node.classList.remove('tab'));
      },
      destroy() { stop(); },
    };
  },
});

const Clock = island({
  create(node) {
    let timer = 0;
    const time = node.appendChild(document.createElement('b')), day = node.appendChild(document.createElement('span'));
    time.className = 'num';
    (function tick() {
      const t = now();
      time.textContent = clock(t);
      day.textContent = dayLabel(t);
      timer = setTimeout(tick, (60 - t % 60) * 1000 + 40);
    })();
    return { update() {}, destroy() { clearTimeout(timer); } };
  },
});

const STAY = { now: 60000, day: 25000, next: 25000 }, DRIFT = 240000, AWAKE = 3000;
const PATH = [[0, 0], [0.4, 0.2], [0.7, 0], [0.5, -0.3], [0, -0.4], [-0.5, -0.3], [-0.7, 0], [-0.4, 0.2]];       // round a small circle

/* The board while nobody touches it: it turns those of its scenes that have something to show, 现在 between any two others, moves
 * by a few pixels so that nothing burns in, and hides the controls and the pointer. */
const Life = island({
  create(node, first) {
    let p = first, sleep = 0, turn = 0, step = 0, at = null, last = 'next';
    const board = node.closest('.board'), plan = () => {
      clearTimeout(turn);
      if (p.scene !== 'now') last = p.scene;
      if (p.turns) turn = setTimeout(on, STAY[p.scene]);
    };
    const on = () => {
      const to = p.scene !== 'now' ? 'now' : last === 'day' && p.next ? 'next' : p.day ? 'day' : 'now';
      if (document.hidden || st.awake || to === p.scene) plan();
      else show(to);
    };
    const drift = setInterval(() => { step = (step + 1) % PATH.length; board.style.setProperty('--dx', PATH[step][0]); board.style.setProperty('--dy', PATH[step][1]); }, DRIFT);
    const wake = (e) => {
      // A browser also reports a pointer that rests while something moves under it.
      const moved = !at || Math.abs(e.clientX - at[0]) + Math.abs(e.clientY - at[1]) > 2, first = !at;
      at = [e.clientX, e.clientY];
      if (!moved || (first && e.type === 'pointermove')) return;
      st.set({ awake: true });
      clearTimeout(sleep);
      sleep = setTimeout(() => st.set({ awake: false }), AWAKE);
    };
    board.addEventListener('pointermove', wake);
    board.addEventListener('pointerdown', wake);
    plan();
    return {
      update(q) { const other = q.turns !== p.turns || q.scene !== p.scene; p = q; if (other) plan(); },
      destroy() { clearTimeout(turn); clearInterval(drift); clearTimeout(sleep); st.set({ awake: false }); },
    };
  },
});
