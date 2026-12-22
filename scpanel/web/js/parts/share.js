/* Taking things out of the page: text to the clipboard, rows as CSV, any part of a page as a picture, the whole page on paper. */

import { tell } from '../core/app.js';
import { pad2 } from '../core/format.js';
import { pictureOf } from './picture.js';
import { toast } from './toast.js';

/** Copy a text and say so. */
export async function copyText(text, said = '已复制') {
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch (e) {
    // Without the clipboard interface (or its permission): the old way, through a selected field.
    const box = document.createElement('textarea');
    box.value = text;
    box.setAttribute('readonly', '');
    box.className = 'offscreen';
    document.body.appendChild(box);
    const at = document.activeElement;
    box.select();
    try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
    box.remove();
    if (at && at.focus) at.focus();
  }
  toast(ok ? said : '没能复制，选中文字再复制', { kind: ok ? 'good' : 'warning' });
  return ok;
}

function save(url, name) {
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  save(url, name);
  // The download reads the address after the click; a minute is enough for the slowest shell.
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

function stampName() {
  const d = new Date();
  return `${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}-${pad2(d.getHours())}${pad2(d.getMinutes())}`;
}

/* ------------------------------------------------------------------ rows */

function cell(v) {
  if (v === null || v === undefined) return '';
  let s = String(v);
  // A spreadsheet would run a text that starts like a formula.
  if (typeof v === 'string' && /^[=+\-@\t\r]/.test(s)) s = "'" + s;
  return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

/** saveRows('usage', ['日期', '卡时'], [['2026-12-21', 512.4], ...]) */
export function saveRows(name, head, rows) {
  const text = '\ufeff' + [head, ...rows].map((r) => r.map(cell).join(',')).join('\r\n') + '\r\n';
  saveBlob(new Blob([text], { type: 'text/csv;charset=utf-8' }), `slai-${name}-${stampName()}.csv`);
}

/** A text as a file. */
export const saveText = (name, text) => saveBlob(new Blob([text], { type: 'text/plain;charset=utf-8' }), `slai-${name}-${stampName()}.txt`);

/* -------------------------------------------------------------- pictures */

const blobOf = (cv) => new Promise((done) => cv.toBlob(done, 'image/png'));

export async function savePicture(root, name) {
  try {
    saveBlob(await blobOf(await pictureOf(root)), `slai-${name}-${stampName()}.png`);
  } catch (e) { toast('没能生成图片', { kind: 'warning' }); }
}

export async function copyPicture(root) {
  try {
    // The picture is handed over as a promise: Safari only allows the clipboard within the click itself.
    const made = pictureOf(root).then(blobOf);
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': made })]);
    toast('图片已复制', { kind: 'good' });
  } catch (e) { toast('没能复制图片，可以改用保存', { kind: 'warning' }); }
}

/** Print the page shown; every print dialog also makes a PDF of it. The macOS app has a dialog of its own. */
export const printPage = () => { if (!tell('print')) window.print(); };
