/* Small controls: a choice among a few values, a menu of values, a search field, a switch, a menu button. */

import { h, classes } from '../core/dom.js';
import { composing } from '../core/keys.js';
import { icon } from './icons.js';

/**
 * One of a few values, all visible: seg({label, value, options: [[value, text], ...], onChange}). The arrow keys move the
 * choice, as with radio buttons.
 */
export function seg({ label, value, options, onChange, class: cls }) {
  const at = options.findIndex((o) => o[0] === value);
  function key(e) {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const n = (Math.max(0, at) + step + options.length) % options.length;
    const next = e.currentTarget.children[n];
    onChange(options[n][0]);
    next.focus();
  }
  return h('div', { class: classes('seg', cls), role: 'radiogroup', 'aria-label': label, onkeydown: key, ref: slide },
    options.map(([v, text, hint], i) => h('button', {
      key: String(v), type: 'button', role: 'radio', 'aria-checked': v === value ? 'true' : 'false', title: hint,
      tabindex: v === value || (at < 0 && i === 0) ? 0 : -1, onclick: () => { if (v !== value) onChange(v); },
    }, text)), h('span', { class: 'seg-thumb', 'aria-hidden': 'true' }));
}

/* The raised part slides to the choice. It is measured after every drawing, because the texts and their size can change. */
const segs = new Set();
function slide(el) {
  segs.add(el);
  // It takes its first place at once, and slides from then on.
  const thumb = el.lastElementChild;
  thumb.style.setProperty('transition', 'none');
  settle(el);
  requestAnimationFrame(() => requestAnimationFrame(() => thumb.style.removeProperty('transition')));
}
function settle(el) {
  const on = el.querySelector('[aria-checked="true"]'), thumb = el.lastElementChild;
  thumb.style.setProperty('--x', on ? on.offsetLeft + 'px' : '0px');
  thumb.style.setProperty('--w', on ? on.offsetWidth + 'px' : '0px');
  thumb.style.setProperty('opacity', on ? 1 : 0);
}
/** Called once after every drawing of the page, and when the size of the text changes. */
export function settleSegs() { for (const el of segs) if (el.isConnected && el.classList.contains('seg')) settle(el); else segs.delete(el); }

/** One of many values. */
export function pick({ label, value, options, onChange, class: cls }) {
  const known = options.some((o) => o[0] === value);
  return h('label', { class: classes('pick', value !== options[0][0] && 'is-set', cls) },
    h('span', { class: 'sr' }, label),
    h('select', { 'aria-label': label, value: known ? value : options[0][0], onchange: (e) => onChange(e.target.value) },
      options.map(([v, text]) => h('option', { key: String(v), value: v }, text))),
    icon('chevron'));
}

export function search({ label, value, onChange, id, hint }) {
  // A picture of the page shows what was looked for, and no empty field.
  return h('label', { class: 'search', title: hint || null, 'data-nopicture': value ? null : true }, icon('search'),
    h('input', {
      type: 'search', id, 'aria-label': label, placeholder: label, value, autocomplete: 'off', spellcheck: 'false',
      oninput: (e) => onChange(e.target.value),
      // Escape in an input method takes back its letters; the browser would empty the whole field as well.
      onkeydown: (e) => { if (e.key !== 'Escape') return; if (composing(e)) e.preventDefault(); else if (e.target.value) { e.stopPropagation(); onChange(''); } },
    }));
}

/** A switch. Its knob is the brightest part of it, on or off; the stroke and the ring say the same without colour. */
export function toggle({ label, value, onChange, disabled }) {
  return h('label', { class: 'toggle' },
    h('input', { type: 'checkbox', role: 'switch', checked: !!value, disabled, onchange: (e) => onChange(e.target.checked) }),
    h('span', { class: 'toggle-track', 'aria-hidden': 'true' }), h('span', null, label));
}

export function button(text, onclick, o = {}) {
  return h('button', { type: o.type || 'button', class: classes('btn', o.main && 'is-main', o.quiet && 'is-quiet', o.class),
    onclick, disabled: o.disabled, title: o.hint, 'aria-label': o.label }, o.icon && icon(o.icon), text);
}
