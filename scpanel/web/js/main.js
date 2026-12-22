/* The start of the interface: the pages, what is drawn on every page, and the keys. */

import { h, classes } from './core/dom.js';
import { after, invalidate, local, mount, onDrawn, startTicking } from './core/app.js';
import { link } from './core/api.js';
import { missing, startData, state } from './core/data.js';
import { bind, forgetChoices, startKeys, undo } from './core/keys.js';
import { mergeServer, watchPrefs } from './core/prefs.js';
import { banner } from './core/status.js';
import { refresh } from './core/refresh.js';
import { boxOf, go, leave, route, setArgs, startRouter } from './core/router.js';
import { forget } from './core/seen.js';
import { watchSize } from './core/size.js';
import { applyTheme, nextTheme, onPaper } from './core/theme.js';
import { empty } from './parts/bits.js';
import { fades } from './parts/fade.js';
import { needsMe, tooEarly, unnamed } from './parts/first.js';
import { rememberCards } from './charts/flight.js';
import { settleSegs } from './parts/controls.js';
import { settleTip } from './charts/core.js';
import { closeRun, drawer } from './parts/drawer.js';
import { help, toggleHelp } from './parts/help.js';
import { closePalette, openPalette, palette, paletteOpen, setPaletteSource } from './parts/palette.js';
import { closePop, popLayer, popOpen, startPops } from './parts/pop.js';
import { printPage } from './parts/share.js';
import { sockets } from './parts/sockets.js';
import { toasts } from './parts/toast.js';
import { find } from './find.js';
import { bar, folded, foldSide, notices, pageName, PAGES, sidebar, strips } from './frame.js';

/* ----------------------------------------------------------------- pages */

/* A page is a module with `view()`, the content, and, where it needs them, `tools()` for the title bar and `keys`. The
 * browser fetches a page when it is first opened; the others follow when there is nothing else to do. */
const LOAD = {
  overview: () => import('./pages/overview.js'), wall: () => import('./pages/wall.js'), timeline: () => import('./pages/timeline.js'),
  usage: () => import('./pages/usage.js'), jobs: () => import('./pages/jobs.js'), pool: () => import('./pages/pool.js'), clusters: () => import('./pages/clusters.js'),
  spot: () => import('./pages/spot.js'), replay: () => import('./pages/replay.js'), members: () => import('./pages/members.js'),
  cci: () => import('./pages/cci.js'), storage: () => import('./pages/storage.js'), events: () => import('./pages/events.js'),
  settings: () => import('./pages/settings.js'), setup: () => import('./pages/setup.js'), board: () => import('./pages/board.js'), mini: () => import('./pages/mini.js'),
};
const loaded = new Map();         // page -> {module, error, busy}

function pageOf(id) {
  let p = loaded.get(id);
  if (!p || (p.error && !p.busy && p.again)) {
    p = { module: null, error: null, busy: true };
    loaded.set(id, p);
    LOAD[id]().then((m) => { p.module = m; p.busy = false; invalidate(); }, (e) => { p.error = e; p.busy = false; invalidate(); });
  }
  return p;
}
const retry = (id) => () => { const p = loaded.get(id); if (p) p.again = true; broken.delete(id); invalidate(); };

/* A page that fails must not take the frame with it: the others still work, and it is tried again with the next data. */
const broken = new Map();
function guarded(id, make) {
  try {
    const tree = make();
    broken.delete(id);
    return tree;
  } catch (e) {
    if (String(broken.get(id)) !== String(e)) console.error(e);
    broken.set(id, e);
    return empty('这一页出错了', { icon: 'critical', note: String((e && e.message) || e), action: { text: '再试一次', run: retry(id) } });
  }
}

/** Before the first answer: an empty plate, seen only when the wait is long enough to be noticed. */
const coming = () => h('section', { key: 'coming', class: 'panel is-coming', role: 'status', 'aria-label': '正在读取' }, sockets(null));
let blank = false;               // the last content was only that plate

/** The page, or before the first round 开始使用, which draws what stands there until then. */
function content(page) {
  const early = tooEarly(page), id = early ? 'setup' : page, p = pageOf(id);
  blank = !p.error && (!p.module || (!state.snap && !link.down));
  if (blank) return coming();
  if (p.error) return empty('这一页没有加载出来', { icon: 'warning', note: String(p.error.message || p.error), action: { text: '再试一次', run: retry(id) } });
  if (!state.snap) return banner() ? empty('还没有拿到数据', { class: 'is-quiet' }) : empty('连不上本机后端', { icon: 'warning', note: '面板会自动再试' });
  if (needsMe(id)) return unnamed();
  return guarded(id, early ? p.module.first : p.module.view);
}
const tools = (id) => { const p = loaded.get(id); return p && p.module && p.module.tools && state.snap && !state.setup && !tooEarly(id) && !needsMe(id) ? guarded(id + ' tools', p.module.tools) : null; };
/* The moment a page shows, when it is not the present: past() of the page gives it. */
const pastOf = (id) => { const p = loaded.get(id); return p && p.module && p.module.past && state.snap && !state.setup ? guarded(id + ' past', p.module.past) : null; };

/* The page on screen stays until the next one has its answers, for a moment at most. They come within some tens of milliseconds;
 * without this every page would show its empty places first and then move everything about. */
const HOLD = 350;
let on = null, due = null, place = [];

/* A page grows while its answers come in. Until it is as high as it was, or until somebody moves it by hand, it is put to its place again. */
let sought = null, soon = 0;
function settlePlaces() {
  clearTimeout(soon);
  if (!sought) return;
  const left = sought.list.filter((p) => { const b = boxOf(p); if (!b) return true; b.scrollTop = p[2]; b.scrollLeft = p[3]; return Math.abs(b.scrollTop - p[2]) > 1 || Math.abs(b.scrollLeft - p[3]) > 1; });
  sought = left.length && Date.now() < sought.until ? { list: left, until: sought.until } : null;
  if (sought) soon = setTimeout(settlePlaces, 80);
}
for (const kind of ['wheel', 'touchstart', 'pointerdown', 'keydown']) window.addEventListener(kind, () => { sought = null; }, { capture: true, passive: true });

const FLY = ['overview', 'wall', 'clusters'];      // cards travel between these; the rest of the page comes in around them

/** What is to be on the screen: {id, tools, main, flight}. */
function current(id, cls = 'page p-' + id) {
  const made = { id, tools: tools(id), kids: content(id), flight: false }, early = blank || missing();
  const drawn = () => { made.main = h('main', { key: 'page-' + id, class: classes(cls, made.flight && 'is-flight') }, made.kids); due = null; return on = made; };
  if (on && on.id === id) { made.flight = on.flight; return drawn(); }
  if (!due || due.id !== id) { due = { id, at: Date.now() + HOLD }; setTimeout(invalidate, HOLD + 1); }
  if (early && Date.now() < due.at) return on || { id, tools: null, main: h('main', { key: 'page', class: cls }, coming()) };
  made.flight = rememberCards() && FLY.includes(id);
  scroll.on = place.some((p) => !p[0] && p[2] > 4);
  after(() => { sought = { list: place, until: Date.now() + 4000 }; settlePlaces(); });
  return drawn();
}

/* -------------------------------------------------------------- the frame */

const narrow = window.matchMedia('(max-width: 1079px)');
narrow.addEventListener('change', invalidate);
const scroll = local('main.scroll', { on: false });

function view() {
  applyTheme();
  forgetChoices();
  if (route.page === 'mini') return current('mini', 'mini').main;
  const next = state.setup && route.page !== 'settings' ? 'setup' : route.page, page = next === 'board' ? current(next, 'board') : current(next);
  const id = next === 'board' ? page.id : next;
  document.title = [id === 'setup' ? '开始使用' : pageName(id), TITLE].filter(Boolean).join(' · ');
  if (page.id === 'board') return [page.main, toasts()];
  return [
    h('div', { key: 'app', class: classes('app', (folded() || narrow.matches) && 'is-folded') }, sidebar(),
      h('div', { id: 'main', class: 'main', 'data-scroll': true, 'data-scrolled': scroll.on, tabindex: '-1', onscroll: (e) => scroll.set({ on: e.currentTarget.scrollTop > 4 }) },
        bar({ title: id === 'setup' ? '开始使用' : pageName(id), tools: page.tools, past: pastOf(id) }), strips(), page.main)),
    drawer(), guarded('palette', palette), popLayer(), help(), toasts(),
  ];
}
const TITLE = document.title;

/* --------------------------------------------------------------- the keys */

function keys() {
  // The small window and the large screen have no frame around them: what opens in it, or leads to another page, would not be seen there.
  const look = () => { if (state.setup) return; toggleHelp(false); openPalette(); }, whole = () => route.page !== 'mini' && route.page !== 'board', big = () => route.page !== 'mini';
  bind('mod+k', look, { when: whole, group: '到处可用', text: '搜索和命令' });
  bind('mod+p', printPage, { when: big, group: '到处可用', text: '打印这一页，存为 PDF' });
  bind('/', () => { const f = document.querySelector('.page input[type=search]'); if (f) { f.focus(); f.select(); } else look(); }, { when: whole, group: '到处可用', text: '找' });
  bind('r', refresh, { group: '到处可用', text: '立即刷新' });
  bind('t', nextTheme, { when: big, group: '到处可用', text: '换深色或浅色' });
  bind('[', foldSide, { when: whole, group: '到处可用', text: '收起或展开侧栏' });
  bind('f', () => { if (route.page === 'board') leave('overview'); else go('board'); }, { when: big, group: '到处可用', text: '大屏' });
  bind('?', () => toggleHelp(), { when: whole, group: '到处可用', text: '记号、名词和快捷键' });
  bind('Escape', () => {
    if (paletteOpen()) closePalette();
    else if (toggleHelp(false)) return true;
    else if (popOpen()) closePop(true);
    else if (route.page === 'board') leave('overview');
    else return closeRun() || undo();
    return true;
  }, { group: '到处可用', text: '关掉打开的，再退回上一步选择' });
  for (const p of PAGES) bind('g ' + p.key, () => go(p.id), { when: big, group: '去哪一页', text: p.name });
}

/* -------------------------------------------------------------- the start */

function fresh() {
  if (state.snap) mergeServer(state.snap.config.ui);
  forget(notices(true));
  invalidate();
}

/* A sheet of paper is as large as the window, and what stands on it as wide as on the screen, so that every drawing keeps its size; it is higher
 * where the page is. Chrome measures the media rules by a sheet of its own, so those about the size of a window hold for the screen alone, and the
 * ones that hold there now are handed on. */
let sheet = null;
window.addEventListener('afterprint', () => onPaper(false));
window.addEventListener('beforeprint', () => {
  onPaper(true);
  // The large screen has no part that scrolls: its sheet is the window.
  const main = document.getElementById('main'), rules = [], high = main ? main.scrollHeight + 16 : window.innerHeight;
  for (const s of document.styleSheets) for (const m of s.cssRules) if (m.media && m.media.mediaText.startsWith('screen and ') && matchMedia(m.media.mediaText.slice(11)).matches) for (const x of m.cssRules) rules.push(x.cssText);
  if (!sheet) { sheet = document.createElement('style'); document.head.appendChild(sheet); }
  sheet.textContent = `@page { size: ${window.innerWidth}px ${high}px; margin: 0; } @media print { ${main ? `.main { width: ${main.clientWidth - 1}px !important; min-height: ${main.clientHeight}px; }` : ''} ${rules.join(' ')} }`;
});

startRouter([...PAGES.map((p) => p.id), 'board', 'mini'], 'overview', (moved, where) => {
  if (moved) { closePop(); place = where; }
  invalidate();
});
// The notification of the macOS app names only the job.
if (route.args.job && !route.page) setArgs({ job: route.args.job }, true);
keys();
startKeys();
startPops();
setPaletteSource(find);
watchPrefs(() => invalidate());
watchSize(invalidate);
link.changed = invalidate;
onDrawn(settlePlaces);
onDrawn(settleSegs);
onDrawn(settleTip);
onDrawn(fades);
startTicking();
mount(document.getElementById('root'), view);
startData(fresh);
const idle = window.requestIdleCallback || ((f) => setTimeout(f, 1200));
if (route.page !== 'mini') idle(() => { for (const id of Object.keys(LOAD)) if (!['setup', 'mini', 'board'].includes(id)) pageOf(id); });
