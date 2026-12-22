/* Draws every page of the panel in Node.js against a running backend and presses what can be pressed.
 *
 *   node pages.mjs <web dir, its js/ with a package.json of type "module"> <http://127.0.0.1:port> <token> [page,page…]
 *
 * The page "drawer" is the details of single jobs, "frame" the search and the notices around the pages.
 * Prints one JSON object: {pages: {id: {text, said, faults, pressed, canvases}}, calls}. `said` is the page as it opens, a | between the pieces of text. */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import vm from 'node:vm';
import { Event, faults, install, texts } from './browser.mjs';

const [web, base, token, only] = process.argv.slice(2);
const PRESS = 'button, [role=button], [role=tab], [role=radio], [role=option], [role=switch], summary, tbody tr, a[href^="#"]';

const tokens = {};
const css = readFileSync(join(web, 'css', 'tokens.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
for (const [, head, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) if (/:root|dark/.test(head)) for (const m of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) tokens[m[1]] = m[2].trim();

const html = await (await fetch(base + '/?t=' + encodeURIComponent(token))).text();
/* A log is always the same one: a start, some hundred steps with a warning and an error in them, a bar, and then two more answers. */
const STEPS = Array.from({ length: 300 }, (_, i) => `[2026-12-22 0${Math.floor(i / 60)}:${String(i % 60).padStart(2, '0')}:10] step ${i + 1}/900 | loss ${(2 - i / 400 + (i * 7 % 13) / 90).toFixed(4)} | lr ${(1e-5 * (1 - i * i / 9e5)).toExponential(2)} | ${(80 + i * 11 % 17 / 4).toFixed(1)}k tok/s`);
const LOG = ['+ torchrun train.py', ...STEPS.slice(0, 120), 'WARNING: a sample was skipped', ...STEPS.slice(120, 200), 'Traceback (most recent call last):', '  File "train.py", line 3, in <module>', 'ValueError: no more data',
  ...STEPS.slice(200), 'eval at step 300 | loss 1.31', 'evaluating:  45%|████▌     | 45/100 [00:45<00:55,  1.0it/s]'];
let asked = 0;
function answers(method, path) {
  if (path === '/api/logs/open') { asked = 0; return { id: 'log' }; }
  if (!path.startsWith('/api/logs/read')) return null;
  const first = asked ? LOG.length + asked - 1 : 0, lines = asked ? [`step ${300 + asked}/900 | loss 1.2${asked} | 81.${asked}k tok/s`] : LOG;
  asked++;
  return { first, next: first + lines.length, lines, partial: asked < 3 ? 'saving' : '', dropped: 0, state: asked < 3 ? 'live' : 'ended' };
}

const w = install({ html, tokens, base, token, answers });
vm.runInThisContext(readFileSync(join(web, 'js', 'boot.js'), 'utf8'));
await import(pathToFileURL(join(web, 'js', 'main.js')).href);
const router = await import(pathToFileURL(join(web, 'js', 'core', 'router.js')).href);
const frame = await import(pathToFileURL(join(web, 'js', 'frame.js')).href);
await w.settle();

const out = { pages: {}, calls: w.calls };
const ids = only ? only.split(',') : [...frame.PAGES.map((p) => p.id), 'board', 'mini'];
const send = (node, type, init) => { try { node.dispatchEvent(new Event(type, Object.assign({ bubbles: true }, init))); } catch (e) { w.thrown(e); } };
const key = (node, k) => send(node, 'keydown', { key: k, code: k });
const area = () => w.document.querySelector('main') || w.root;
const pieces = (node) => node.nodeType === 3 ? [node.data.trim()].filter(Boolean) : [...node.childNodes].flatMap(pieces);
const open = async (id) => { if (router.route.page !== id || Object.keys(router.route.args).length) { router.go(id); await w.settle(); } };

/* Every button, row and link in a part of the page, one after the other, each from the page as it was: `again` brings it back. */
async function press(page, part, again, from, outside) {
  const tried = new Set();
  for (let i = 0; i < 90; i++) {
    const name = (e) => e.tagName + '|' + e.className + '|' + (e.getAttribute('aria-label') || e.textContent).replace(/\d+/g, '0').slice(0, 40);
    const next = part() && [...part().querySelectorAll(PRESS)].find((e) => !tried.has(name(e)) && !e.disabled && !(outside && e.closest(outside)));
    if (!next) break;
    tried.add(name(next));
    page.pressed++;
    try { next.focus(); next.click(); } catch (e) { w.thrown(e); }
    // What plays does not come to rest by itself: it may run for a while, then it is stopped.
    await w.settle(8, true);
    const plays = w.document.querySelector('[data-playing]');
    if (plays) { await w.settle(60, true); plays.click(); }
    await w.settle();
    if (faults.length > from && page.at === undefined) page.at = name(next);
    key(w.document.activeElement || w.document.body, 'Escape');
    if (page.pressed % 6 === 0) key(w.document.body, 'Escape');
    await w.settle();
    await again();
  }
}

/* Pointing at everything that is drawn: each chart answers with its tooltip. */
function pointAt(part) {
  for (const plot of [...part.querySelectorAll('canvas'), ...part.querySelectorAll('svg')].slice(0, 60)) {
    for (const [x, y] of [[.02, .1], [.3, .4], [.55, .55], [.8, .75], [.99, .98]]) send(plot, 'pointermove', { clientX: x * innerWidth, clientY: y * innerHeight });
    send(plot, 'pointerleave');
  }
}

/* The drawer with one job: one that runs, first what is known of it and then its log, one that waits, and one that is over. */
async function drawer(page, from) {
  const s = await (await fetch('/api/snapshot', { headers: { 'X-SCPanel-Token': token } })).json(), mine = s.jobs.filter((j) => j.mine), keyOf = (j) => `${j.name}:${j.uid}`;
  const runs = mine.find((j) => j.phase === 'running' && j.started && !/^eval/.test(j.display_name)), part = () => w.document.querySelector('#drawer');
  for (const [job, tab] of [[runs, 'about'], [runs, 'log'], [mine.find((j) => !j.started), 'about'], [s.recent.find((j) => j.mine !== false), 'about']]) {
    if (!job) continue;
    const again = async () => {
      if (router.route.page !== 'jobs' || router.route.args.job !== keyOf(job)) { router.go('jobs', { job: keyOf(job) }); await w.settle(); }
      const seg = part() && [...part().querySelectorAll('[role=radio]')].find((e) => e.textContent === (tab === 'log' ? '日志' : '概况'));
      if (seg && seg.getAttribute('aria-checked') !== 'true') { seg.click(); await w.settle(); }
    };
    await again();
    if (!part()) { page.missing = keyOf(job); continue; }
    page.text += part().textContent;
    pointAt(part());
    await press(page, part, again, from);
  }
}

/* What the search shows for each of these words, and where its first line leads; then the notices: one of them taken note of and back again. */
async function surroundings(page) {
  const s = await (await fetch('/api/snapshot', { headers: { 'X-SCPanel-Token': token } })).json(), run = s.jobs.find((j) => j.mine && j.started), all = (sel, node = w.document) => [...node.querySelectorAll(sel)];
  if (w.document.querySelector('.find').disabled) return;       // nothing is set up yet
  if (run) page.run = { name: run.name, title: run.display_name };
  page.found = {};
  for (const typed of ['', '总览', 'zonglan', '被收回', '一半可能', ...(run ? [run.display_name, run.name, run.name.slice(0, 5)] : []), 'zz qq']) {
    key(w.document.body, 'Escape');
    router.go('wall');
    await w.settle();
    w.document.querySelector('.find').click();
    await w.settle();
    const field = w.document.querySelector('#palette-field');
    field.value = typed;
    send(field, 'input');
    await w.settle();
    const list = w.document.querySelector('#palette-list');
    page.text += list.textContent;
    const told = page.found[typed] = { text: list.textContent, groups: all('.palette-group', list).map((g) => [g.getAttribute('aria-label'), all('.palette-item', g).map((x) => x.querySelector('.palette-title').textContent)]) };
    key(field, 'ArrowDown');
    key(field, 'ArrowUp');
    await w.settle();
    if (typed) key(w.document.querySelector('#palette-field'), 'Enter');
    await w.settle();
    told.at = [router.route.page, Object.assign({}, router.route.args)];
    page.pressed++;
  }
  // Typed and sent off at once, before the list has been drawn.
  key(w.document.body, 'Escape');
  await w.settle();
  w.document.querySelector('.find').click();
  await w.settle();
  const field = w.document.querySelector('#palette-field');
  field.value = '用量';
  send(field, 'input');
  key(field, 'Enter');
  await w.settle();
  page.hasty = router.route.page;
  const bell = () => w.document.querySelector('.bar-end .tb'), count = () => Number(/^\d+/.exec(bell().getAttribute('aria-label') || '') || 0);
  key(w.document.body, 'Escape');
  router.go('storage');
  await w.settle();
  page.bell = [count()];
  if (!page.bell[0]) return;
  bell().click();
  await w.settle();
  page.text += w.document.querySelector('.notices').textContent;
  for (const word of ['知道了', '再提醒']) {
    all('.notice-ok').find((x) => x.textContent === word).click();
    await w.settle();
    page.bell.push(count());
    page.pressed++;
  }
}

for (const id of ids) {
  const from = faults.length, painted = texts.length;
  if (id === 'drawer' || id === 'frame') {
    const page = out.pages[id] = { text: '', canvases: 0, pressed: 0, words: [] };
    try { await (id === 'drawer' ? drawer(page, from) : surroundings(page)); } catch (e) { w.thrown(e); }
    page.words = texts.splice(painted);
    page.faults = faults.slice(from);
    continue;
  }
  await open(id);
  const page = out.pages[id] = { text: area().textContent, said: pieces(area()).join('|'), canvases: area().querySelectorAll('canvas').filter((c) => c.__drawn).length, pressed: 0, words: [] };
  pointAt(area());
  // The keys of everything that takes the focus and is no control of the browser's own.
  for (const spot of area().querySelectorAll('[tabindex="0"]').slice(0, 20)) {
    spot.focus();
    for (const k of ['ArrowRight', 'ArrowDown', 'End', 'ArrowLeft', 'ArrowUp', 'Home', 'Enter', 'Escape']) key(spot, k);
    await w.settle();
    await open(id);
  }
  await press(page, area, () => open(id), from, 'aside, nav');
  page.words = texts.splice(painted);
  page.faults = faults.slice(from);
}
process.stdout.write(JSON.stringify(out), () => process.exit(0));
