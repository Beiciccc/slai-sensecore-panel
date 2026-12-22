/* A card on a canvas, drawn as .tile in the styles, so that it looks the same whether a page uses elements or a canvas.
 *
 *   corner(size)                       the corner of a card of this size, in CSS px
 *   tile(ctx, x, y, w, h, color)       a card: a flat colour, a faint light from above, a bright line at its upper edge
 *   dark(ctx, x, y, w, h)              a card that is held without work: dark metal with a rim
 *   outline(ctx, x, y, w, h, color)    a place that is asked for or left: an outline and nothing in it
 *   basin(ctx, x, y, w, h)             what cards stand in, cut into the plate
 *   PAUSE, RING, START, GONE           the signs on a card, on a grid of 18: holds its memory without computing, has nothing loaded,
 *                                      has only just begun, was taken away (this one is filled)
 */

import { unit } from '../core/size.js';
import { rgb, tone } from './core.js';

export const PAUSE = 'M6.4 5v8M11.6 5v8';
export const RING = 'M5 9a4 4 0 1 0 8 0a4 4 0 1 0 -8 0z';
export const START = 'M7 5.2v7.6L13 9z';
export const GONE = 'M4.6 6.2h8.8L9 12.6z';

export const corner = (size) => Math.min(2.4 * unit(), size * 0.12);

const box = (ctx, x, y, w, h, r) => { ctx.beginPath(); ctx.roundRect(x, y, w, h, Math.max(0, r)); };
const isDark = () => rgb(tone('--ink'))[0] > 128;

export function tile(ctx, x, y, w, h, color) {
  const r = corner(Math.min(w, h));
  ctx.fillStyle = color;
  box(ctx, x, y, w, h, r);
  ctx.fill();
  if (Math.min(w, h) < 9) return;
  ctx.fillStyle = `rgba(255,255,255,${isDark() ? 0.13 : 0.2})`;
  ctx.fillRect(x + r / 2, y, w - r, 1);
}

export function outline(ctx, x, y, w, h, color, width = 1.25) {
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  box(ctx, x + width / 2, y + width / 2, w - width, h - width, corner(Math.min(w, h)) - width / 2);
  ctx.stroke();
}

export function basin(ctx, x, y, w, h) {
  ctx.fillStyle = tone('--well');
  box(ctx, x, y, w, h, 2 * unit());
  ctx.fill();
}
