/* A part of the page as a picture. An HTML page cannot be painted to a canvas, so it is drawn by hand from what the browser
 * has laid out: backgrounds with plain gradients, outlines, borders, texts, SVG and canvas charts, and the marks that stand
 * in ::before and ::after. What carries data-nopicture (buttons, for example) is left out.
 *
 *   pictureOf(element, scale) → Promise<canvas>
 */

import { clamp } from '../core/format.js';
import { fitText, tone } from '../charts/core.js';

/** The parts of a list in CSS; commas inside of brackets belong to a part. */
function split(text) {
  const out = [];
  let depth = 0, from = 0;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === '(') depth++;
    else if (text[i] === ')') depth--;
    else if (text[i] === ',' && !depth) { out.push(text.slice(from, i).trim()); from = i + 1; }
  }
  return [...out, text.slice(from).trim()];
}

const COLOR = /(?:rgba?|color)\([^)]*\)|#[0-9a-f]+|transparent/;
const solid = (color) => !!color && color !== 'transparent' && !/^rgba\(.*,\s*0\)$|\/\s*0\)$/.test(color);

/* ------------------------------------------------------------------- SVG */

const SVG_STYLES = ['fill', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-opacity', 'stroke-dasharray', 'stroke-linecap',
  'stroke-linejoin', 'opacity', 'font-family', 'font-size', 'font-weight', 'font-stretch', 'font-variant-numeric', 'letter-spacing',
  'text-anchor', 'dominant-baseline', 'visibility', 'display', 'paint-order'];

/* An SVG on its own does not know the page's styles, so they are written onto a copy. A chart may write a little beyond its
 * own box; m is the margin that is drawn with it. */
async function svgImage(svg, w, h) {
  const copy = svg.cloneNode(true), from = [svg, ...svg.querySelectorAll('*')], to = [copy, ...copy.querySelectorAll('*')];
  from.forEach((node, i) => {
    const s = getComputedStyle(node);
    to[i].removeAttribute('class');
    to[i].setAttribute('style', SVG_STYLES.map((k) => k + ':' + s.getPropertyValue(k)).join(';'));
  });
  const box = (svg.getAttribute('viewBox') || `0 0 ${w} ${h}`).split(/[\s,]+/).map(Number);
  const m = getComputedStyle(svg).overflow === 'visible' && Math.abs(box[2] - w) < 1 && Math.abs(box[3] - h) < 1 ? 16 : 0;
  copy.setAttribute('width', w + 2 * m);
  copy.setAttribute('height', h + 2 * m);
  copy.setAttribute('viewBox', [box[0] - m, box[1] - m, box[2] + 2 * m, box[3] + 2 * m].join(' '));
  copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  const img = new Image();
  return new Promise((done) => {
    img.onload = () => done([img, m]);
    img.onerror = () => done(null);
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(copy));
  });
}

/* ------------------------------------------------------- boxes and their fill */

function outline(ctx, x, y, w, h, radius) {
  const r = clamp(radius || 0, 0, Math.min(w, h) / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

/* linear-gradient(…) as a fill for a box; null for every other image. */
function gradient(ctx, image, x, y, w, h) {
  const m = /^(repeating-)?linear-gradient\((.*)\)$/.exec(image);
  if (!m) return null;
  const parts = split(m[2]), turn = /^(-?[\d.]+)deg$/.exec(parts[0]), side = /^to (\w+)$/.exec(parts[0]);
  if (turn || side) parts.shift();
  const a = (turn ? Number(turn[1]) : side ? { top: 0, right: 90, left: 270 }[side[1]] ?? 180 : 180) * Math.PI / 180, dx = Math.sin(a), dy = -Math.cos(a);
  const long = Math.abs(w * dx) + Math.abs(h * dy), X = x + (w - dx * long) / 2, Y = y + (h - dy * long) / 2, stops = [];
  if (!long) return null;
  for (const part of parts) {
    const color = COLOR.exec(part);
    if (!color) return null;
    const at = part.slice(color.index + color[0].length).trim();
    for (const v of at ? at.split(/\s+/) : [null]) stops.push([color[0], v === null ? null : v.endsWith('%') ? parseFloat(v) / 100 * long : parseFloat(v)]);
  }
  if (stops[0][1] === null) stops[0][1] = 0;
  if (stops[stops.length - 1][1] === null) stops[stops.length - 1][1] = long;
  let last = stops[0][1];
  stops.forEach((s, i) => {
    if (s[1] === null) { let k = i; while (stops[k][1] === null) k++; s[1] = last + (stops[k][1] - last) / (k - i + 1); }
    last = s[1] = Math.max(last, s[1]);
  });
  const fill = ctx.createLinearGradient(X, Y, X + dx * long, Y + dy * long), period = m[1] ? last - stops[0][1] : 0;
  for (let base = 0; base < long; base += period) {
    for (const [color, v] of stops) fill.addColorStop(clamp((base + v) / long, 0, 1), color);
    if (!period) break;
  }
  return fill;
}

/* The outlines among an element's shadows (no offset, no blur): [[colour, width, inside]], in the order they are painted. */
function rings(shadow) {
  if (!shadow || shadow === 'none') return [];
  return split(shadow).map((one) => {
    const color = COLOR.exec(one), [x, y, blur, spread] = (one.replace(COLOR, '').match(/-?[\d.]+(?=px)/g) || []).map(Number);
    return color && solid(color[0]) && !x && !y && !blur && spread > 0 ? [color[0], spread, one.includes('inset')] : null;
  }).filter(Boolean).reverse();
}

/* A box as the style says: colour, gradients, outlines. */
function box(ctx, s, x, y, w, h) {
  const radius = s.borderTopLeftRadius.endsWith('%') ? Math.min(w, h) * parseFloat(s.borderTopLeftRadius) / 100 : parseFloat(s.borderTopLeftRadius) || 0;
  if (solid(s.backgroundColor)) { outline(ctx, x, y, w, h, radius); ctx.fillStyle = s.backgroundColor; ctx.fill(); }
  if (s.backgroundImage !== 'none') {
    const sizes = split(s.backgroundSize), places = split(s.backgroundPosition), whole = [w, h];
    const px = (v, of) => !v || v === 'auto' ? of : v.endsWith('%') ? of * parseFloat(v) / 100 : parseFloat(v);
    split(s.backgroundImage).map((image, i) => [image, sizes[i % sizes.length].split(' '), places[i % places.length].split(' ')]).reverse().forEach(([image, size, place]) => {
      const own = whole.map((of, k) => px(size[k], of)), at = whole.map((of, k) => px(place[k] || '0px', of - own[k]) || 0);
      const fill = gradient(ctx, image, x + at[0], y + at[1], ...own);
      if (!fill) return;
      ctx.save();
      outline(ctx, x, y, w, h, radius);
      ctx.clip();
      ctx.fillStyle = fill;
      ctx.fillRect(x + at[0], y + at[1], ...own);
      ctx.restore();
    });
  }
  for (const [color, width, inside] of rings(s.boxShadow)) {
    const d = inside ? width / 2 : -width / 2;
    outline(ctx, x + d, y + d, w - 2 * d, h - 2 * d, Math.max(0, radius - d));
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
  }
  return radius;
}

function borders(ctx, s, b, radius) {
  for (const side of ['Top', 'Right', 'Bottom', 'Left']) {
    const t = parseFloat(s[`border${side}Width`]), color = s[`border${side}Color`];
    if (!t || s[`border${side}Style`] === 'none' || !solid(color)) continue;
    if (radius > 2) {
      outline(ctx, b.left + t / 2, b.top + t / 2, b.width - t, b.height - t, radius);
      ctx.strokeStyle = color;
      ctx.lineWidth = t;
      ctx.stroke();
      return;
    }
    ctx.fillStyle = color;
    // A box of nothing but borders is a triangle: the key of a wave.
    if (side === 'Top' && b.width <= parseFloat(s.borderLeftWidth) + parseFloat(s.borderRightWidth)) {
      ctx.beginPath();
      ctx.moveTo(b.left, b.top);
      ctx.lineTo(b.right, b.top);
      ctx.lineTo(b.left + b.width / 2, b.top + t);
      ctx.fill();
      continue;
    }
    const upright = side === 'Left' || side === 'Right', long = upright ? b.height : b.width, dash = s[`border${side}Style`] === 'dashed' ? 2 * t : 0;
    for (let at = 0; at < long; at += dash ? 2 * dash : long) {
      const n = Math.min(dash || long, long - at);
      ctx.fillRect(side === 'Right' ? b.right - t : b.left + (upright ? 0 : at), side === 'Bottom' ? b.bottom - t : b.top + (upright ? at : 0), upright ? t : n, upright ? n : t);
    }
  }
}

/* A mark in ::before or ::after. Its place is only known when it is positioned within its element. */
function mark(ctx, node, which, own, b, fade) {
  const s = getComputedStyle(node, which);
  if (s.content === 'none' || s.content === 'normal' || s.position !== 'absolute' || own.position === 'static' || s.display === 'none' || s.visibility === 'hidden') return;
  const [left, top, w, h] = [s.left, s.top, s.width, s.height].map(parseFloat);
  if (!(w > 0 && h > 0) || !isFinite(left + top)) return;
  // How far it is moved from there: in pixels, or in parts of its own size.
  const move = (v, size) => v ? v.endsWith('%') ? parseFloat(v) / 100 * size : parseFloat(v) || 0 : 0;
  const by = s.translate && s.translate !== 'none' ? s.translate.split(' ') : [], turn = (/^matrix\((.*)\)$/.exec(s.transform || '') || ['', '0,0'])[1].split(',').slice(-2).map(Number);
  const x = left + move(by[0], w) + turn[0], y = top + move(by[1], h) + turn[1];
  ctx.globalAlpha = fade * Number(s.opacity);
  box(ctx, s, b.left + parseFloat(own.borderLeftWidth) + x, b.top + parseFloat(own.borderTopWidth) + y, w, h);
}

/* ----------------------------------------------------------------- texts */

/* The lines a text node is broken into, with the place of each. */
function textLines(node) {
  const range = document.createRange(), out = [], text = node.nodeValue;
  let from = 0, top = null, line = null;
  range.selectNodeContents(node);
  const all = range.getClientRects();
  if (!all.length) return out;
  if (all.length === 1) return [[text, all[0]]];
  for (let i = 0; i < text.length; i++) {
    range.setStart(node, i);
    range.setEnd(node, i + 1);
    const b = range.getClientRects()[0];
    if (!b || !b.width) continue;
    if (top !== null && Math.abs(b.top - top) > b.height / 2) { out.push([text.slice(from, i), line]); from = i; line = null; }
    top = b.top;
    line = line ? { left: Math.min(line.left, b.left), top: line.top, width: b.right - Math.min(line.left, b.left), height: b.height } : b;
  }
  if (line) out.push([text.slice(from), line]);
  return out;
}

const WIDTHS = { 75: 'condensed', 87.5: 'semi-condensed', 100: 'normal', 112.5: 'semi-expanded', 125: 'expanded', 150: 'extra-expanded' };
/** The keyword for a width of the font: a canvas does not take percentages. */
function widthOf(stretch) {
  const v = parseFloat(stretch);
  return isFinite(v) ? WIDTHS[Object.keys(WIDTHS).reduce((a, b) => Math.abs(b - v) < Math.abs(a - v) ? b : a)] : stretch || 'normal';
}

function write(ctx, node, clip) {
  const s = getComputedStyle(node.parentElement);
  ctx.font = `${s.fontWeight} ${widthOf(s.fontStretch)} ${s.fontSize} ${s.fontFamily}`;
  ctx.fillStyle = s.color;
  ctx.textBaseline = 'alphabetic';
  if ('letterSpacing' in ctx) ctx.letterSpacing = s.letterSpacing === 'normal' ? '0px' : s.letterSpacing;
  const m = ctx.measureText('国g');
  for (const [raw, line] of textLines(node)) {
    let text = raw.replace(/\s+/g, ' '), whole = true;
    const room = clip ? clip.right - line.left : Infinity;
    if (s.textOverflow === 'ellipsis' && line.width > room + 1) { text = fitText(ctx, text, room); whole = false; }
    // Some browsers do not know the wide cut of the font on a canvas: the text is stretched to the width it has on the page.
    const got = ctx.measureText(text).width, by = whole && got > 0 ? Math.max(0.75, Math.min(1.4, line.width / got)) : 1;
    ctx.save();
    ctx.translate(line.left, line.top + (line.height - m.fontBoundingBoxAscent - m.fontBoundingBoxDescent) / 2 + m.fontBoundingBoxAscent);
    ctx.scale(by, 1);
    ctx.fillText(text, 0, 0);
    ctx.restore();
  }
}

/* --------------------------------------------------------------- the page */

/* What is painted later covers what came before: first by z-index, then the placed ones over the others, then in order. */
function painted(node) {
  const kids = [...node.childNodes].map((kid, i) => {
    const s = kid.nodeType === Node.ELEMENT_NODE ? getComputedStyle(kid) : null;
    return { kid, i, z: s ? Number(s.zIndex) || 0 : 0, over: s && s.position !== 'static' ? 1 : 0 };
  });
  return kids.sort((a, b) => a.z - b.z || a.over - b.over || a.i - b.i).map((x) => x.kid);
}

export async function pictureOf(root, scale = 2) {
  const area = root.getBoundingClientRect(), pad = 20, W = area.width + 2 * pad, H = area.height + 2 * pad;
  const cv = document.createElement('canvas'), ctx = cv.getContext('2d');
  cv.width = Math.round(W * scale);
  cv.height = Math.round(H * scale);
  ctx.scale(scale, scale);
  ctx.fillStyle = tone('--raise');
  ctx.fillRect(0, 0, W, H);
  ctx.translate(pad - area.left, pad - area.top);

  /* clip: the box beyond which nothing can be seen, once there is one. */
  async function draw(node, fade, clip) {
    if (node.nodeType === Node.TEXT_NODE) {
      if (!node.nodeValue.trim()) return;
      ctx.globalAlpha = fade;
      write(ctx, node, clip);
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE || node.hasAttribute('data-nopicture')) return;
    const s = getComputedStyle(node), b = node.getBoundingClientRect(), f = fade * Number(s.opacity);
    if (s.display === 'none' || s.visibility === 'hidden' || !f) return;
    if (clip && b.width && b.height && (b.top >= clip.bottom || b.bottom <= clip.top || b.left >= clip.right || b.right <= clip.left)) return;
    ctx.globalAlpha = f;
    if (node instanceof HTMLCanvasElement) {
      if (b.width && b.height) ctx.drawImage(node, b.left, b.top, b.width, b.height);
      return;
    }
    if (node instanceof SVGSVGElement) {
      const made = b.width && b.height ? await svgImage(node, b.width, b.height) : null;
      if (made) ctx.drawImage(made[0], b.left - made[1], b.top - made[1], b.width + 2 * made[1], b.height + 2 * made[1]);
      return;
    }
    const cut = s.overflow !== 'visible';
    if (cut && (!b.width || !b.height)) return;
    if (b.width && b.height) {
      borders(ctx, s, b, box(ctx, s, b.left, b.top, b.width, b.height));
      mark(ctx, node, '::before', s, b, f);
    }
    // What stands in a field, and which entry of a menu was chosen: neither has a box of its own.
    const menu = node.tagName === 'SELECT', said = menu ? (node.selectedOptions[0] || {}).textContent : node instanceof HTMLInputElement && /^(search|text)$/.test(node.type) ? node.value : '';
    if (said) {
      ctx.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
      ctx.fillStyle = s.color;
      ctx.textBaseline = 'middle';
      ctx.fillText(fitText(ctx, said, b.width), b.left + parseFloat(s.paddingLeft), b.top + b.height / 2);
    }
    if (cut) { ctx.save(); ctx.beginPath(); ctx.rect(b.left, b.top, b.width, b.height); ctx.clip(); }
    if (!menu) for (const kid of painted(node)) await draw(kid, f, cut ? b : clip);
    if (cut) ctx.restore();
    if (b.width && b.height) mark(ctx, node, '::after', s, b, f);
  }
  for (const kid of painted(root)) await draw(kid, 1, null);
  return cv;
}
