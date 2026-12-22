/* Light, dark, or as the system has it. The choice is a preference; the page itself only ever has data-theme="light" or
 * "dark" on its root, so the styles need no media query of their own. */

import { pref, setPref } from './prefs.js';
import { paintNow, themeChanged } from '../charts/core.js';
import { drawNow, invalidate, tell } from './app.js';

const system = window.matchMedia('(prefers-color-scheme: dark)');
export const THEMES = ['auto', 'light', 'dark'];
export const theme = () => pref('theme', 'auto', THEMES);
export const isDark = () => document.documentElement.dataset.theme === 'dark';

let paper = false;
/** What the page shows: the choice, or light while it is printed. */
const wanted = () => { const t = theme(); return paper ? 'light' : t === 'auto' ? (system.matches ? 'dark' : 'light') : t; };

let told = null;
/** Put the chosen theme on the page and tell the window around it (the macOS app colours its own parts). */
export function applyTheme() {
  const t = theme(), real = wanted(), root = document.documentElement;
  if (told !== t) { told = t; tell({ theme: t }); }
  if (root.dataset.theme === real && root.dataset.ready) return;
  root.dataset.theme = real;
  root.dataset.ready = '1';
  themeChanged();
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = getComputedStyle(root).getPropertyValue('--win0').trim();
}

export function setTheme(t) {
  setPref('theme', t);
  // Everything changes at once, without each part fading by itself.
  document.documentElement.classList.add('no-move');
  applyTheme();
  requestAnimationFrame(() => requestAnimationFrame(() => document.documentElement.classList.remove('no-move')));
}
/** Paper is light. The page is printed as soon as this returns, so it is drawn anew without waiting for a frame, and back again afterwards. */
export function onPaper(on) {
  const root = document.documentElement;
  paper = on;
  if (root.dataset.theme !== wanted()) {
    root.classList.add('no-move');
    applyTheme();
    drawNow();
    paintNow();
  }
  if (!on) requestAnimationFrame(() => root.classList.remove('no-move'));
}
export const nextTheme = () => setTheme(isDark() ? 'light' : 'dark');
// Colours that a page works out while it is drawn (the ramp of a tile, for example) need the page drawn again.
system.addEventListener('change', () => { applyTheme(); invalidate(); });
for (const q of ['(prefers-contrast: more)', '(forced-colors: active)']) window.matchMedia(q).addEventListener('change', () => { themeChanged(); invalidate(); });
