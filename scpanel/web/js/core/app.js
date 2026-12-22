/* The render loop and the small pieces of state that belong to the interface. */

import { render } from './dom.js';
import { beginRender, endRender } from './data.js';
import { keyed } from './keys.js';

let root = null, view = null, due = false;

/** Draw again before the next frame; many calls in one frame draw once. A hidden window waits until it is seen. */
export function invalidate() {
  if (due || !root) return;
  due = true;
  if (document.hidden) return;
  requestAnimationFrame(draw);
}

function draw() {
  due = false;
  beginRender();
  let tree;
  try { tree = view(); } finally { endRender(); }
  const held = place();
  render(root, tree);
  for (const f of afters.splice(0)) f();
  keep(held);
  for (const f of drawn) f();
}

/* Who works with the keys would lose the place with a button that a drawing takes away (知道了, 放弃) or switches off while it works (立即刷新).
 * It goes to the next thing that can be reached in the same part of the page, and back to the button as soon as that can be pressed again. */
const REACH = 'a[href], button, input, select, textarea, [tabindex="0"]';
let off = null;
function place() {
  const on = keyed() ? document.activeElement : null;
  if (!on || on === document.body || !root.contains(on)) return null;
  const part = on.closest('[role="dialog"], section, form, nav, header') || root, all = [...part.querySelectorAll(REACH)], i = all.indexOf(on);
  return { on, kind: on.className, next: i < 0 ? [] : [...all.slice(i + 1), ...all.slice(0, i).reverse()] };
}
function keep(held) {
  const free = () => !document.activeElement || document.activeElement === document.body || document.activeElement.disabled, take = (x) => { if (x) x.focus({ preventScroll: true }); };
  if (off && (!off.isConnected || !off.disabled)) { const b = off; off = null; if (b.isConnected && free()) take(b); }
  if (!held || (held.on.isConnected && !held.on.disabled) || !free()) return;
  if (held.on.isConnected) off = held.on; else {
    // Rather one of the same kind: whoever acknowledges one notice goes on with the next.
    const there = held.next.filter((x) => x.isConnected && !x.disabled && x.tabIndex >= 0);
    take(there.find((x) => x.className === held.kind) || there[0]);
  }
}

/** Draw at once, for whoever cannot wait for the next frame. */
export function drawNow() { if (root) draw(); }

/** Tell the window of the macOS app something; false where the page is not in one. */
export function tell(what) {
  const to = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.shell;
  if (to) try { to.postMessage(what); } catch (e) { /* an older window */ }
  return !!to;
}

const afters = [];
/** Run f once the page is drawn (to move the focus or the scroll position, for example). */
export function after(f) { afters.push(f); }

const drawn = [];
/** Run f after every drawing of the page. */
export function onDrawn(f) { drawn.push(f); }

export function mount(node, f) {
  root = node;
  view = f;
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && due) requestAnimationFrame(draw);
  });
  due = true;
  draw();
}

/* ----------------------------------------------------------- local state */

const boxes = new Map();

/**
 * State that outlives a render, by name: const st = local('jobs.sort', {by: 'created'}); st.set({by: 'name'}) draws again.
 * It lasts as long as the page is open; what should last longer is a preference (prefs.js) or an argument (router.js).
 */
export function local(name, initial) {
  let box = boxes.get(name);
  if (!box) {
    box = Object.assign({}, initial);
    Object.defineProperty(box, 'set', {
      value(patch) {
        let differs = false;
        for (const k of Object.keys(patch)) if (box[k] !== patch[k]) { box[k] = patch[k]; differs = true; }
        if (differs) invalidate();
      },
    });
    boxes.set(name, box);
  }
  return box;
}

/* ----------------------------------------------------------- the ticking */

/* Texts such as "3 分钟前" change without new data: elements with data-ago are brought up to date in place. */
import { ago, now } from './format.js';

export function startTicking() {
  setInterval(() => {
    if (document.hidden) return;
    const t = now();
    for (const node of document.querySelectorAll('[data-ago]')) {
      const text = ago(Number(node.dataset.ago), t) + (node.dataset.after || '');
      if (node.textContent !== text) node.textContent = text;
    }
  }, 1000);
}
