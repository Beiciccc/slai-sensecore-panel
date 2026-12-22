/* The size everything is drawn at. The styles count in rem, and a large window has a larger one; what is laid out by a
 * script counts in the same unit: rem(26) is the height of 26rem in pixels, unit() is 1 in a normal window. */

let size = 0;
const read = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 10;

export const unit = () => (size || (size = read())) / 10;
export const rem = (n) => Math.round(n * unit() * 10);

/** Call `f` when the size changes. */
export function watchSize(f) {
  window.addEventListener('resize', () => { const was = size, now = read(); if (now !== was) { size = now; if (was) f(); } });
}
