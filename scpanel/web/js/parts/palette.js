/* The search (⌘K): one field for runs, pages, projects, members, commands and words. What there is to find comes from find.js. */

import { h, classes } from '../core/dom.js';
import { after, local } from '../core/app.js';
import { composing } from '../core/keys.js';
import { icon } from './icons.js';

const st = local('palette', { open: false, text: '', at: 0 });
let source = () => ({ entries: [] }), back = null;

/** make(typed) returns {entries, rest, busy, none}, as find.js does. An entry: {id, group, title, also: said after it, note: at the right end, text: a line below,
 * words: what else it is found by, about: it is found by this alone, icon or mark or color, keys, weight, rank: among those with the letters typed the higher
 * one stands first, strict: only what was typed letter by letter finds it, run}. */
export function setPaletteSource(make) { source = make; }

export function openPalette() {
  if (st.open) return;
  back = document.activeElement;
  st.set({ open: true, text: '', at: 0 });
  after(() => { const f = document.getElementById('palette-field'); if (f) f.focus(); });
}

export function closePalette() {
  if (!st.open) return;
  st.set({ open: false });
  if (back && back.isConnected && back.focus) back.focus({ preventScroll: true });
  back = null;
}
export const paletteOpen = () => st.open;

/* ---------------------------------------------------------------- search */

/* How well `text` answers what was typed: every word must appear, at the start of a word it counts more, and letters that
 * are only in order ("anoj" for "agent-node-s01-j") count least, and not at all where `whole`. 0: not at all. Also gives the places to mark. */
export function score(text, query, whole) {
  const t = text.toLowerCase();
  let total = 0;
  const marks = [];
  for (const q of query.toLowerCase().split(/\s+/).filter(Boolean)) {
    let i = t.indexOf(q);
    if (i >= 0) {
      let best = i;
      for (; i >= 0; i = t.indexOf(q, i + 1)) if (i === 0 || /[^a-z0-9]/.test(t[i - 1])) { best = i; break; }
      const start = best === 0 || /[^a-z0-9]/.test(t[best - 1]);
      total += (start ? 60 : 30) + Math.min(20, q.length * 4) - Math.min(10, best / 4) + (t === q ? 40 : 0);
      for (let k = 0; k < q.length; k++) marks.push(best + k);
      continue;
    }
    if (whole || q.length < 3) return { value: 0, marks: [] };
    let at = -1, gaps = 0;
    const found = [];
    for (const c of q) {
      const next = t.indexOf(c, at + 1);
      if (next < 0) return { value: 0, marks: [] };
      if (at >= 0) gaps += next - at - 1;
      found.push(next);
      at = next;
    }
    if (gaps > q.length * 3) return { value: 0, marks: [] };
    total += Math.max(1, 14 - gaps);
    marks.push(...found);
  }
  return { value: total, marks };
}

function marked(text, marks) {
  if (!marks.length) return text;
  const on = new Set(marks), out = [];
  let run = '', was = false;
  for (let i = 0; i <= text.length; i++) {
    const now = on.has(i);
    if (i === text.length || now !== was) {
      if (run) out.push(was ? h('mark', null, run) : run);
      run = '';
      was = now;
    }
    if (i < text.length) run += text[i];
  }
  return out;
}

/* The groups with what they show, in the order of their best entry, what words and marks mean after all that one can go to: [{name, items: [{e, marks}]}].
 * Without anything typed all entries, as they come. */
const LAST = ['名词', '记号'], MOST = { 名词: 3, 记号: 3, 按状态看: 3 };
function results(q, { entries, rest }) {
  const groups = [], of = (name) => groups.find((g) => g.name === name) || groups[groups.push({ name, items: [], n: 0 }) - 1];
  if (!q) { for (const e of entries) of(e.group).items.push({ e, marks: [] }); return groups; }
  const out = [], typed = q.toLowerCase(), words = typed.split(/\s+/), none = { value: 0, marks: [] };
  for (const e of entries) {
    const a = e.about ? none : score(e.title, q), more = e.about || e.words, b = more ? score(more, q, true) : none, title = e.about ? '' : e.title.toLowerCase(), exact = words.every((w) => title.includes(w));
    if ((!a.value && !b.value) || (e.strict && !exact)) continue;
    // Who types a whole name means that one, whatever else begins with it.
    out.push({ e, exact, rank: title === typed ? Infinity : exact ? e.rank || 0 : -1, value: Math.max(a.value, b.value * 0.8) + (e.weight || 0) / 10, marks: a.value >= b.value * 0.8 ? a.marks : [] });
  }
  for (const r of out.sort((a, b) => b.value - a.value)) { const g = of(r.e.group); g.items.push(r); if (r.exact) g.n++; }
  for (const g of groups) {
    if (g.items.some((r) => r.e.rank)) g.items.sort((a, b) => a.rank === b.rank ? 0 : b.rank - a.rank);
    g.items = g.items.slice(0, MOST[g.name] || 8);
    const last = g.n > g.items.length ? rest(g.name, q, g.n) : null;
    if (last) g.items.push({ e: last, marks: [] });
  }
  return groups.sort((a, b) => LAST.indexOf(a.name) - LAST.indexOf(b.name));
}

/* What is found for what stands in the field now, in one list too, and which of it is chosen. */
function look() {
  const q = st.text.trim(), all = source(q), groups = results(q, all);
  if (!groups.length && !all.busy && all.none) groups.push({ name: '', items: [{ e: all.none, marks: [] }] });
  const flat = groups.flatMap((g) => g.items);
  return { q, all, groups, flat, at: Math.min(st.at, Math.max(0, flat.length - 1)) };
}

export function palette() {
  if (!st.open) return null;
  const { q, all, groups, flat, at } = look(), run = (r) => { closePalette(); r.e.run(); };

  function key(e) {
    if (composing(e)) return;
    // Keys come faster than the list is drawn: what counts is what was typed by now, not what is on screen.
    const { flat, at } = look();
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || (e.ctrlKey && (e.key === 'n' || e.key === 'p'))) {
      e.preventDefault();
      const d = e.key === 'ArrowDown' || e.key === 'n' ? 1 : -1;
      st.set({ at: flat.length ? (at + d + flat.length) % flat.length : 0 });
      after(() => { const x = document.querySelector('.palette [aria-selected="true"]'); if (x) x.scrollIntoView({ block: 'nearest' }); });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (flat[at]) run(flat[at]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closePalette();
    } else if (e.key === 'Tab') e.preventDefault();
  }

  let n = -1;
  return h('div', { class: 'palette-back', onpointerdown: (e) => { if (e.target === e.currentTarget) closePalette(); } },
    h('div', { class: 'palette', role: 'dialog', 'aria-modal': 'true', 'aria-label': '搜索和命令' },
      h('div', { class: 'palette-top' }, icon('search'),
        h('input', {
          id: 'palette-field', type: 'text', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'palette-list',
          'aria-activedescendant': flat.length ? 'palette-' + at : null, 'aria-label': '搜索任务、页面、设置和名词',
          placeholder: '搜索任务、页面、设置和名词', value: st.text, autocomplete: 'off', spellcheck: 'false',
          oninput: (e) => st.set({ text: e.target.value, at: 0 }), onkeydown: key,
        }),
        h('kbd', null, 'esc')),
      h('div', { class: 'palette-list', id: 'palette-list', role: 'listbox', 'data-fade': true },
        q && !groups.some((g) => g.name) && !all.busy ? h('p', { key: 'none', class: 'none' }, `没有找到“${q}”`) : null,
        groups.map((g) => h('div', { key: g.name, class: 'palette-group', role: 'group', 'aria-label': g.name },
          g.name ? h('div', { class: 'palette-name' }, g.name) : null,
          g.items.map((r) => {
            const i = ++n;
            return h('div', {
              key: r.e.id, id: 'palette-' + i, role: 'option', 'aria-selected': i === at ? 'true' : 'false',
              class: classes('palette-item', i === at && 'is-at', r.e.text && 'is-word'),
              onpointermove: () => { if (st.at !== i) st.set({ at: i }); },
              onclick: () => run(r),
            },
            r.e.color ? h('span', { class: 'swatch', style: { '--c': r.e.color } }) : r.e.mark || icon(r.e.icon || 'arrow'),
            h('span', { class: 'palette-title' }, marked(r.e.title, r.marks)),
            r.e.also ? h('span', { class: 'palette-also' }, r.e.also) : null,
            r.e.text ? h('span', { class: 'palette-text' }, r.e.text) : null,
            r.e.note ? h('span', { class: 'palette-note' }, r.e.note) : null,
            r.e.keys && r.e.keys.length ? h('span', { class: 'palette-keys' }, r.e.keys.map((k) => h('kbd', { key: k }, k))) : null);
          }))),
        all.busy ? h('p', { key: 'busy', class: 'none' }, all.busy) : null)));
}
