/* What the pages show: the snapshot, and the other answers a page asks for while it is on screen.
 *
 * A page calls use('/api/runs', {hours: 24}) while it renders and gets what is there now. The first call starts the
 * request; the page is drawn again when the answer comes, and the answer is renewed for as long as a page on screen goes
 * on asking for it.
 */

import { api, address, setDown } from './api.js';

const entries = new Map();        // address -> {url, data, error, at, every, busy, follow}
const slots = new Map();          // slot -> the last entry with data, shown while another range loads
const KEEP_MS = 10 * 60 * 1000;

let wanted = new Set();           // asked for in the last render
let asking = new Set();           // asked for in the render under way
let bare = 0;                     // how many of those have nothing to show yet
let changed = () => {};
let who = null;

export const state = { snap: null, at: 0, setup: false };

/**
 * The answer of a GET: {data, error, pending, old, at}. `pending`: the first answer for these parameters has not come;
 * `data` is then the last one of the same slot (the path and whose runs, unless opts.slot names it), marked `old`; none when the request
 * failed: what was asked for before must not stand under the name of what is asked for now.
 * opts.every: seconds between renewals (default 30, 0: never). opts.follow: also after each collection.
 */
export function use(path, params, opts = {}) {
  const url = address(path, params);
  let e = entries.get(url);
  if (!e) {
    e = { url, data: undefined, error: null, at: 0, tried: 0, every: 30, busy: false, follow: false, seen: 0 };
    entries.set(url, e);
  }
  e.every = opts.every === undefined ? 30 : opts.every;
  e.follow = !!opts.follow;
  e.seen = Date.now();
  asking.add(url);
  const slot = opts.slot || path + ' ' + ((params && params.scope) || '');
  if (e.data !== undefined) {
    // The newest ones only: every run that was looked at has one of its own.
    slots.delete(slot);
    slots.set(slot, e);
    if (slots.size > 64) slots.delete(slots.keys().next().value);
  }
  if (!e.busy && e.data === undefined && !e.tried) load(e);
  if (e.data !== undefined) return { data: e.data, error: e.error, pending: false, old: false, at: e.at, busy: e.busy };
  const last = e.error ? null : slots.get(slot);
  if (!last && !e.error) bare++;
  return { data: last ? last.data : undefined, error: e.error, pending: !e.error, old: !!last, at: 0, busy: e.busy };
}

async function load(e) {
  e.busy = true;
  e.tried = Date.now();
  let data, error = null;
  try { data = await api(e.url); } catch (err) { error = err; }
  e.busy = false;
  // It was thrown away meanwhile, as everything is when the account or the workspace becomes another one.
  if (entries.get(e.url) !== e) return;
  if (error) e.error = error;
  else { e.data = data; e.error = null; e.at = Date.now(); }
  changed();
}

/**
 * What went wrong with two or more of the answers on screen for the same reason, so that it can be said once:
 * {message, n, blank: how many of them have nothing to show, at: when the oldest of the others came}, or null.
 */
export function trouble() {
  const by = new Map();
  for (const url of wanted) {
    const e = entries.get(url);
    if (!e || !e.error) continue;
    const t = by.get(e.error.message) || { message: e.error.message, n: 0, blank: 0, at: 0 };
    t.n++;
    if (e.data === undefined) t.blank++; else if (!t.at || e.at < t.at) t.at = e.at;
    by.set(t.message, t);
  }
  return [...by.values()].filter((t) => t.n > 1).sort((a, b) => b.n - a.n)[0] || null;
}

/** Ask again now: everything on screen, or the addresses that start with `prefix`. */
export function renew(prefix) {
  for (const e of entries.values()) {
    if (prefix && !e.url.startsWith(prefix)) continue;
    if (wanted.has(e.url)) { if (!e.busy) load(e); }
    else if (!e.busy) entries.delete(e.url);
  }
}

/** Around a render: what it asked for is what stays fresh. */
export function beginRender() { asking = new Set(); bare = 0; }
export function endRender() { wanted = asking; }
/** While rendering: is an answer still missing for something that was asked for so far? */
export const missing = () => bare > 0;

function sweep() {
  const t = Date.now();
  for (const [url, e] of entries) {
    if (wanted.has(url)) {
      // A failed request is tried again soon, however seldom its answer is renewed, but not at once.
      const every = e.error ? Math.min(e.every || 30, 30) : e.every;
      if (!e.busy && every && t - e.tried > Math.max(e.error ? 10 : 2, every) * 1000) load(e);
    } else if (!e.busy && t - e.seen > KEEP_MS) entries.delete(url);
  }
}

/* -------------------------------------------------------------- snapshot */

let snapTimer = 0, snapBusy = null;

function plan() {
  clearTimeout(snapTimer);
  const s = state.snap;
  let sec = s && s.config && s.config.ui_refresh_seconds ? s.config.ui_refresh_seconds : 5;
  if (failing) sec = Math.min(Math.max(sec, 5), 15);
  if (document.hidden) sec = Math.max(sec, 30);
  snapTimer = setTimeout(() => loadSnapshot(), sec * 1000);
}

let failing = false;

export function loadSnapshot() {
  if (snapBusy) return snapBusy;
  snapBusy = (async () => {
    try {
      const old = state.snap;
      const s = await api(address('/api/snapshot', { since: old && !old.setup_required ? old.generated_at : undefined }), { ms: 20000 });
      // The backend is back: what could not reach it is asked for at once.
      if (failing) for (const e of entries.values()) if (e.error && e.error.network && wanted.has(e.url) && !e.busy) load(e);
      failing = false;
      setDown(null);
      if (s && !s.unchanged) {
        const now = s.config.workspace + '|' + s.config.user_name;
        if (who !== null && who !== now) { entries.clear(); slots.clear(); }
        who = now;
        state.snap = s;
        state.at = Date.now();
        state.setup = !!s.setup_required;
        for (const e of entries.values()) if (e.follow && !e.error && wanted.has(e.url) && !e.busy) load(e);
        changed();
      }
    } catch (err) {
      failing = true;
      setDown(err);
    }
    snapBusy = null;
    plan();
  })();
  return snapBusy;
}

/** Start: `onChange` is called whenever something on screen may look different. */
export function startData(onChange) {
  changed = onChange;
  setInterval(() => { if (!document.hidden) sweep(); }, 1000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) { loadSnapshot(); sweep(); }
  });
  return loadSnapshot();
}
