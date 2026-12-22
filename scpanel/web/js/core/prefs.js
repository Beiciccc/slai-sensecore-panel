/* Display preferences.
 *
 * They are saved in the backend's config.json ("ui"), because the desktop windows get a new port and fresh web storage on
 * every launch. localStorage only caches them, so that the first paint already uses them. Values are booleans, finite
 * numbers and strings of at most 256 characters, names are small letters, digits and _. The backend refuses the whole object
 * when one of them is not, so such a one is never kept.
 *
 * The panel can be open more than once (the app, its small window, a tab), and the backend replaces the object as a whole: a page saves only what
 * was changed on it, on top of what stands there by then.
 */

import { api, post } from './api.js';

const CACHE_KEY = 'scpanel.ui', NAME = /^[a-z][a-z0-9_]{0,31}$/;
const clean = (v) => v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).filter(([k]) => NAME.test(k))) : {};

function cached() {
  try { return clean(JSON.parse(window.localStorage.getItem(CACHE_KEY) || '{}')); } catch (e) { return {}; }
}

/* The backend writes the saved theme into <html data-theme> when it serves the page, so that the first paint is right even
 * with empty web storage; boot.js notes it as data-chosen. It wins over the local cache. */
function served() {
  const t = document.documentElement.getAttribute('data-chosen');
  return t === 'light' || t === 'dark' ? t : null;
}

let ui = cached();
const touched = new Set();          // changed on this page and not saved yet, so they win over the backend's copy when it arrives
let server = {}, mine = {};         // that copy, as the last snapshot brought it, and what this page has saved since it was opened
let timer = 0, saving = false, again = false, loaded = false;
let onChange = () => {};
if (served()) ui.theme = served();

function store() {
  try { window.localStorage.setItem(CACHE_KEY, JSON.stringify(ui)); } catch (e) { /* only a cache */ }
}

/** The saved value, or `dflt` when there is none or it is not one of `allowed`. */
export function pref(key, dflt, allowed) {
  const v = ui[key];
  if (v === undefined || v === null || typeof v !== typeof dflt) return dflt;
  return allowed && !allowed.includes(v) ? dflt : v;
}

export function setPref(key, value) {
  if (!NAME.test(key) || (typeof value === 'string' && value.length > 256)) return;
  if (ui[key] === value) return;
  ui[key] = value;
  touched.add(key);
  store();
  clearTimeout(timer);
  timer = setTimeout(save, 800);
  onChange(key, value);
}

const changed = () => Object.fromEntries([...touched].map((k) => [k, ui[k]]));

async function save() {
  timer = 0;
  // What was saved before must have been seen first: it may be all there is.
  if (!loaded) { timer = setTimeout(save, 800); return; }
  if (saving) { again = true; return; }
  saving = true;
  try {
    const theirs = clean((await api('/api/config')).ui), sent = changed();
    await post('/api/config', { ui: Object.assign({}, theirs, sent) });
    Object.assign(mine, sent);
    // One that was changed once more in the meantime goes with the next.
    for (const k of Object.keys(sent)) if (ui[k] === sent[k]) touched.delete(k);
  } catch (e) { /* it applies on this page, and goes with the next one that is saved */ }
  saving = false;
  if (again) { again = false; save(); }
}

/* What was changed just before the page goes away is sent at once, on top of the copy that was seen last. */
window.addEventListener('pagehide', () => {
  if (!loaded || !touched.size) return;
  clearTimeout(timer);
  timer = 0;
  post('/api/config', { ui: Object.assign({}, server, mine, changed()) }, { keepalive: true }).catch(() => {});
});

/* What may change under somebody's eyes when it was changed in another window. A range or an order would move what is being read. */
const LIVE = ['theme', 'side_folded', 'seen', 'hello'];

/** Called with config.ui of every snapshot. */
export function mergeServer(saved) {
  const theirs = clean(saved);
  if (loaded) {
    // What is another value than the last time was changed elsewhere. One that is the same can be older than what was saved here since.
    const news = LIVE.filter((k) => theirs[k] !== server[k] && theirs[k] !== ui[k] && theirs[k] !== undefined && !touched.has(k));
    // What this page saved has arrived, or it was changed elsewhere since.
    for (const k of Object.keys(mine)) if (theirs[k] !== server[k]) delete mine[k];
    server = theirs;
    for (const k of news) ui[k] = theirs[k];
    if (news.length) { store(); onChange(null, null); }
    return;
  }
  loaded = true;
  server = theirs;
  if (!Object.keys(theirs).length) {
    // Nothing is saved on this backend yet: start from what this browser remembers.
    for (const k of Object.keys(ui)) touched.add(k);
    if (touched.size && !timer) timer = setTimeout(save, 800);
    return;
  }
  const local = ui;
  ui = Object.assign({}, theirs);
  for (const k of touched) ui[k] = local[k];
  store();
  onChange(null, null);
}

export const watchPrefs = (f) => { onChange = f; };
