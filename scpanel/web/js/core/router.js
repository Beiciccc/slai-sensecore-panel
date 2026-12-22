/* Where the person is: "#jobs?project=agent&state=running" is the page `jobs` with two arguments.
 *
 * What a page shows by filter, and the job whose details are open, are arguments, so that Back goes back to it. */

// Addresses of earlier versions.
const OLD = { workspace: 'clusters', nodes: 'wall', queue: 'spot', users: 'members' };

/** `came`: whether this page was reached from another one of the panel, so that Back leads there. */
export const route = { page: '', args: {}, came: false };

let pages = new Set(), home = '', changed = () => {};

// Every step keeps how far the page and the lists in it were scrolled when it was left, for Back.
let at = 0, next = 1;
const places = new Map(), orders = new Map(), moved = new Set();
const box = () => document.getElementById('main');
/* A list is found again by its class, or that of the box it is in, and by which of them it is. */
function keep() {
  const b = box();
  orders.set(at, [...chosen]);
  if (!b) return;
  const inner = [...moved].filter((x) => x !== b && b.contains(x) && (x.scrollTop || x.scrollLeft)).map((x) => { const name = '.' + (x.classList[0] || x.parentElement.classList[0] + ' > ' + x.localName); return [name, [...b.querySelectorAll(name)].indexOf(x), x.scrollTop, x.scrollLeft]; });
  places.set(at, [[null, 0, b.scrollTop, b.scrollLeft], ...inner]);
  for (const x of moved) if (!b.contains(x)) moved.delete(x);      // what is still there stays scrolled, and says so only once
}
const TOP = [[null, 0, 0, 0]];
/** The box a place is about, null as long as it is not there. */
export const boxOf = ([name, n]) => name ? (box() && box().querySelectorAll(name)[n]) || null : box();

// How many steps lead back out of the page on screen to the one it was opened from; 0: it was opened by its address.
let deep = 0;
/** Back to the page from which this one was opened, as it was. To `other` where there is none. */
export function leave(other) { if (deep) window.history.go(-deep); else go(other); }

// The arguments in the order in which they were chosen, for Escape.
const chosen = new Map();
let turn = 0;
export const turnOf = (name) => chosen.get(name) || 0;

function parse(hash) {
  const text = hash.replace(/^#/, '');
  const cut = text.indexOf('?');
  let page = cut < 0 ? text : text.slice(0, cut);
  const args = {};
  if (cut >= 0) for (const [k, v] of new URLSearchParams(text.slice(cut + 1))) args[k] = v;
  page = OLD[page] || page;
  return { page: pages.has(page) ? page : home, args };
}

export function hashFor(page, args) {
  const q = new URLSearchParams();
  for (const k of Object.keys(args || {})) {
    const v = args[k];
    if (v !== undefined && v !== null && v !== '' && v !== false) q.set(k, v === true ? '1' : String(v));
  }
  const s = q.toString();
  return '#' + page + (s ? '?' + s : '');
}

/** Go to a page. With `replace` the step is not kept for Back (typing in a filter, for example). */
export function go(page, args, replace) {
  const hash = hashFor(page, args);
  if (hash === window.location.hash) return;
  keep();
  if (page !== route.page) deep = replace ? 0 : 1; else if (deep && !replace) deep++;
  if (replace) window.history.replaceState({ step: at, deep }, '', hash);
  else window.history.pushState({ step: at = next++, deep }, '', hash);
  read(TOP);
}

/** Change some arguments of the page on screen; null takes one away. */
export function setArgs(patch, replace) { go(route.page, Object.assign({}, route.args, patch), replace); }

function read(place, order = []) {
  const now = parse(window.location.hash), other = now.page !== route.page;
  if (other) chosen.clear();
  turn++;
  for (const k of Object.keys(now.args)) if (other || now.args[k] !== route.args[k]) chosen.set(k, turn);
  for (const [k, n] of order) if (k in now.args) chosen.set(k, n);      // a step one comes back to knows it
  Object.assign(route, now, { came: other && at > 0 });
  changed(other, place);
}

/** onChange(moved, place): whether it is another page, and how far it and its lists are to be scrolled: [[class, which of them, top, left]]. */
export function startRouter(names, first, onChange) {
  pages = new Set(names);
  home = first;
  changed = onChange;
  // Loaded again, the page goes on from the step it was.
  const was = window.history.state;
  if (was && Number.isInteger(was.step)) { at = was.step; deep = was.deep || 0; }
  next = at + 1;
  window.history.replaceState({ step: at, deep }, '');
  window.addEventListener('popstate', (e) => {
    keep();
    // An address typed by hand, or set by the small window of the app, is a step without a number until now.
    const own = !!e.state && Number.isInteger(e.state.step);
    at = own ? e.state.step : next;
    deep = (own && e.state.deep) || 0;
    next = Math.max(next, at + 1);
    if (!own) window.history.replaceState({ step: at, deep }, '');
    read(places.get(at) || TOP, orders.get(at));
  });
  document.addEventListener('scroll', (e) => { if (e.target instanceof Element) moved.add(e.target); }, { capture: true, passive: true });
  // A link inside the page is a step like any other.
  document.addEventListener('click', (e) => {
    const a = e.target instanceof Element && e.target.closest('a[href^="#"]');
    if (!a || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    const to = parse(a.getAttribute('href'));
    if (to.page !== route.page || hashFor(to.page, to.args) !== hashFor(route.page, route.args)) go(to.page, to.args);
    else if (box()) box().scrollTo({ top: 0, behavior: 'smooth' });
  });
  Object.assign(route, parse(window.location.hash));
}
