/* Keyboard shortcuts. They do not fire while something is being typed, except those with a modifier. */

/** Whether a key belongs to an input method that has not finished yet. WebKit sends the last one, which takes the letters over, only after it has. */
import { turnOf } from './router.js';

export const composing = (e) => e.isComposing || e.keyCode === 229;

let key = false;
for (const [type, on] of [['keydown', true], ['pointermove', false], ['pointerdown', false]]) window.addEventListener(type, () => { key = on; }, { capture: true, passive: true });
/** Whether a key was used last, and not the pointer: then the focus is what the person goes by. */
export const keyed = () => key;

const mac = /Mac/.test(navigator.platform || '') || /Mac OS X/.test(navigator.userAgent);

/** How a shortcut is written on this system: keyText('mod+k') → "⌘K" or "Ctrl K". */
export function keyText(k) {
  const parts = k.split('+');
  const last = parts.pop();
  const name = { ArrowLeft: '←', ArrowRight: '→', ArrowUp: '↑', ArrowDown: '↓', ' ': '空格', Escape: 'esc', Enter: '回车' }[last] || (last.length === 1 ? last.toUpperCase() : last);
  if (mac) return parts.map((p) => ({ mod: '⌘', shift: '⇧', alt: '⌥' })[p]).join('') + name;
  return parts.map((p) => ({ mod: 'Ctrl', shift: 'Shift', alt: 'Alt' })[p]).concat(name).join(' ');
}

const bound = [];
/**
 * bind('mod+k', f), bind('g o', f) (one key after the other). f may return false to let the browser have the key.
 * o: {when: () => whether it applies now, text and group: how the list of shortcuts names it}
 */
export function bind(keys, f, o = {}) { bound.push(Object.assign({ keys, f }, o)); }

/** The shortcuts with a name, by group: [[group, [{keys, text}]]]. */
export function shortcuts() {
  const groups = new Map();
  for (const b of bound) {
    if (!b.text) continue;
    if (!groups.has(b.group)) groups.set(b.group, []);
    const list = groups.get(b.group), same = list.find((x) => x.text === b.text);
    if (same) same.keys.push(b.keys);
    else list.push({ keys: [b.keys], text: b.text });
  }
  return [...groups];
}

/* What Escape takes back on a page: its last choice first. A page says so while it is drawn, the outer choice before the inner one:
 * `if (project) undoes(() => setArgs({ project: null })); if (day) undoes(() => setArgs({ day: null }));`
 * Filters stand side by side, none within another: with the name of its argument the one that was set last goes first. */
let choices = [];
export const undoes = (f, name) => { choices.push({ f, name }); };
export const forgetChoices = () => { choices = []; };
/** Take back the last choice. False when there is none. */
export function undo() {
  let last = choices.pop();
  if (!last) return false;
  if (last.name) for (const c of choices) if (c.name && turnOf(c.name) > turnOf(last.name)) last = c;
  last.f();
  return true;
}

let first = '', firstAt = 0;

export function startKeys() {
  window.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || composing(e)) return;
    const mod = mac ? e.metaKey : e.ctrlKey;
    const other = mac ? e.ctrlKey : e.metaKey;
    if (other) return;
    const t = e.target;
    const typing = t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) &&
      !(t.tagName === 'INPUT' && /^(checkbox|radio|button|range)$/.test(t.type)));
    if (typing && !mod && e.key !== 'Escape') return;
    const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    let name = (mod ? 'mod+' : '') + (e.altKey ? 'alt+' : '') + (e.shiftKey && (e.key.length > 1 || mod) ? 'shift+' : '') + key;
    const now = Date.now();
    if (first && now - firstAt < 1200) {
      const two = bound.find((b) => b.keys === first + ' ' + name && (!b.when || b.when()));
      first = '';
      if (two) { if (two.f(e) !== false) e.preventDefault(); return; }
    }
    first = '';
    for (const b of bound) {
      if (b.keys !== name || (b.when && !b.when())) continue;
      if (b.f(e) !== false) e.preventDefault();
      return;
    }
    if (!mod && !e.altKey && bound.some((b) => b.keys.startsWith(name + ' '))) { first = name; firstAt = now; }
  });
}
