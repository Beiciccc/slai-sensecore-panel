/* The pins: the requests that wait outside the die. One line per request, the one that starts first on top; the longer it
 * will still take, the further it stands away from the die.
 *
 * h(Pins, {label, edge: 'left'|'right' (the side of the die they stand at), now, hours: how far the axis goes,
 *          title, items: [{key, p50, p80 (minutes from now) or null, starting: it is about to run, gpus, color, name}],
 *          pending: the times are on their way, so nothing is said about them yet,
 *          tip: (item) => content, onPick(key)})
 * An outlined square per card stands at the time by which half of such requests had started, a line runs on to the time
 * by which eight of ten had. The squares of one request stand in two rows where there is room. `title` stands above the times.
 * What is starting stands at the present. Requests of which nobody can say when they start stand below the axis, where the
 * place of a square means nothing. The pins are buttons: Tab reaches them, the arrows go from one to the next.
 */

import { island, svgEl } from '../core/dom.js';
import { clamp, clock, isNum, monthDay, num, sum } from '../core/format.js';
import { unit } from '../core/size.js';
import { hideTip, onWidth, showTip } from './core.js';

const DAY = 1440;

function build(host, first) {
  let p = first, W = 0, H = 0, at = null, last = '';
  const svg = svgEl('svg', { class: 'plot pins', role: 'group' });
  host.classList.add('is-fill');
  host.appendChild(svg);

  const timeOf = (q) => q.starting ? '启动中' : q.p50 >= DAY ? monthDay(p.now + q.p50 * 60) : clock(p.now + q.p50 * 60);
  function pin(q) {
    const said = q.starting ? '启动中' : isNum(q.p50) ? `约 ${timeOf(q)} 开跑` : p.pending ? '在排队' : '开跑时间说不准';
    return svgEl('g', { class: 'pin', 'data-key': q.key, role: 'button', tabindex: '-1', 'aria-label': `${q.name}，${num(q.gpus)} 张，${said}`, style: { '--c': q.color } });
  }

  function draw() {
    const u = unit(), left = p.edge === 'left', X = (d) => left ? W - d : d, had = svg.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    const timed = (x) => !p.pending && (x.starting || isNum(x.p50)), known = p.items.filter(timed).sort((a, b) => !!b.starting - !!a.starting || a.p50 - b.p50), open = p.items.filter((x) => !timed(x));
    const cell = 11 * u, across = Math.max(1, Math.floor((W + 2.5 * u) / cell)), lines = Math.min(Math.ceil(sum(open, (x) => x.gpus) / across), known.length ? 3 : Math.max(1, Math.floor((H - 18 * u) / cell)));
    svg.setAttribute('width', W);
    svg.setAttribute('height', H);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('aria-label', p.label || '');
    svg.textContent = '';
    const end = known.length ? axis(known, { u, left, X, room: H - (open.length ? 32 * u + lines * cell : 0) }) + 20 * u : 0;
    if (open.length) unknown(open, end, { u, left, cell, across, lines });
    light(at);
    const pins = [...svg.querySelectorAll('.pin')], back = pins.find((g) => g.dataset.key === had);
    if (pins.length) (back || pins[0]).setAttribute('tabindex', '0');
    if (back) back.focus({ preventScroll: true });
  }

  /** The requests with a time, and under them the axis; returns where it ends. */
  function axis(known, { u, left, X, room }) {
    const head = p.title ? 17 * u : 0, word = 37 * u, span = p.hours * 60, high = room - head - 20 * u, pitch = clamp(high / known.length, 9 * u, 24 * u);
    const fit = Math.max(1, Math.floor(high / pitch + 0.02)), shown = known.slice(0, known.length > fit ? Math.max(1, Math.floor((high - 15 * u) / pitch)) : fit), rest = known.length - shown.length;
    const size = Math.min(8.5 * u, pitch - 2.5 * u), from = 9 * u, two = pitch >= 2 * size + 2.5 * u, cols = (q) => two ? Math.ceil(q.gpus / 2) : q.gpus, end = W - word - from, after = (q) => q.starting ? 0 : q.p50;
    // The axis is as long as leaves room for all squares of every request.
    const field = Math.max(end * 0.3, Math.min(...shown.map((q) => (end - cols(q) * size) / clamp(after(q) / span, 0.1, 1)), end - size)), x = (min) => from + clamp(min / span, 0, 1) * field, bottom = head + shown.length * pitch + (rest ? 15 * u : 0);
    const grid = svgEl('g', { class: 'grid' }), step = field / p.hours > 30 * u ? 1 : field / p.hours > 15 * u ? 2 : field / p.hours > 8 * u ? 4 : 6;
    for (let hr = 0; hr <= p.hours; hr += step) {
      const line = Math.round(X(x(hr * 60) + (hr ? size / 2 : 0))) + 0.5;
      grid.appendChild(svgEl('line', { x1: line, x2: line, y1: head, y2: bottom }));
    }
    const words = (text, d, y, cls, outer) => { const node = svgEl('text', { class: cls, x: X(d), y, 'text-anchor': left === !!outer ? 'start' : 'end' }); node.textContent = text; return node; };
    const far = Math.min(W, x(span) + size / 2 + 18 * u);
    grid.append(words('现在', 5 * u, bottom + 14 * u, 'tick is-now'));
    // Both words need their own place; in a narrow dock the times beside the rows are enough.
    if (far - (26 + 7 * String(num(p.hours)).length) * u - 8 * u > 29 * u) grid.append(words(`+${num(p.hours)} 小时`, far, bottom + 14 * u, 'tick', true));
    svg.appendChild(grid);
    if (head) svg.appendChild(words(p.title, W, 10 * u, 'tick', true));
    const every = Math.max(1, Math.ceil(13.5 * u / pitch));
    shown.forEach((q, i) => {
      const Y = head + Math.round((i + 0.5) * pitch) + 0.5, x0 = x(after(q)), n = Math.min(cols(q), Math.max(1, Math.floor((from + end - x0) / size))), x1 = x0 + n * size, g = pin(q);
      g.appendChild(svgEl('rect', { class: 'hit', x: 0, y: Y - pitch / 2, width: W, height: pitch }));
      g.appendChild(svgEl('rect', { class: 'pad', x: left ? W - 3 * u : 0, y: Y - Math.min(3.5 * u, pitch * 0.3), width: 3 * u, height: Math.min(7 * u, pitch * 0.6) }));
      g.appendChild(svgEl('line', { x1: X(3 * u), x2: X(x0), y1: Y, y2: Y }));
      if (!q.starting && isNum(q.p80) && q.p80 > q.p50) {
        const late = Math.max(x1, x(q.p80) + size / 2);
        g.appendChild(svgEl('line', { class: 'late', x1: X(x1), x2: X(late), y1: Y, y2: Y }));
        if (q.p80 <= span) g.appendChild(svgEl('line', { class: 'late', x1: X(late), x2: X(late), y1: Y - 2.5 * u, y2: Y + 2.5 * u }));
      }
      for (let k = 0; k < Math.min(q.gpus, n * (two ? 2 : 1)); k++) {
        const pair = two && q.gpus > 1, c = pair ? k >> 1 : k, a = X(x0 + c * size), b = X(x0 + (c + 1) * size), top = pair && k + 1 === q.gpus && k % 2 === 0 ? Y - size / 2 : pair ? Y - size + (k % 2) * size : Y - size / 2;
        g.appendChild(svgEl('rect', { class: 'sq', x: Math.min(a, b) + 0.7, y: top + 0.7, width: size - 1.4, height: size - 1.4 }));
      }
      if (i % every === 0) {
        const text = words(timeOf(q), W, Y, 'tick' + (i ? '' : ' is-first'), true);
        text.setAttribute('dominant-baseline', 'central');
        g.appendChild(text);
      }
      svg.appendChild(g);
    });
    if (rest) svg.appendChild(words(`另 ${num(rest)} 个更晚`, W, head + shown.length * pitch + 11.5 * u, 'tick', true));
    return bottom;
  }

  /** The requests without a time, from the outer edge inwards: a square per card. */
  function unknown(list, y0, { u, left, cell, across, lines }) {
    const size = cell - 2.5 * u, top = y0 + (y0 ? 12 * u : 0), text = svgEl('text', { class: 'tick', x: left ? 0 : W, y: top + 10 * u, 'text-anchor': left ? 'start' : 'end' });
    text.textContent = p.pending ? '' : `${num(sum(list, (q) => q.gpus))} 张说不准`;
    svg.appendChild(text);
    let k = 0;
    for (const q of list) {
      const g = pin(q);
      for (let j = 0; j < q.gpus && k < across * lines; j++, k++) {
        const d = (k % across) * cell, x = left ? d : W - d - size, y = top + 17 * u + Math.floor(k / across) * cell;
        g.append(svgEl('rect', { class: 'hit', x: x - 1.25 * u, y: y - 1.25 * u, width: cell, height: cell }), svgEl('rect', { class: 'sq', x: x + 0.7, y: y + 0.7, width: size - 1.4, height: size - 1.4 }));
      }
      if (g.firstChild) svg.appendChild(g);
    }
  }

  function light(key) { at = key; for (const g of svg.querySelectorAll('.pin')) g.classList.toggle('is-lit', g.dataset.key === key); }
  const find = (e) => { const g = e.target.closest && e.target.closest('.pin'); return g ? p.items.find((x) => x.key === g.dataset.key) : null; };
  svg.addEventListener('pointermove', (e) => {
    const q = find(e), key = q ? q.key : null;
    if (key !== at) light(key);
    if (q && p.tip) showTip(host, e.clientX, e.clientY, p.tip(q)); else hideTip(host);
  });
  svg.addEventListener('pointerleave', () => { light(null); hideTip(host); });
  svg.addEventListener('click', (e) => { const q = find(e); if (q && p.onPick) p.onPick(q.key, e.target.closest('.pin')); });
  svg.addEventListener('focusin', (e) => {
    const q = find(e);
    for (const g of svg.querySelectorAll('.pin')) g.setAttribute('tabindex', g === e.target ? '0' : '-1');
    if (!q || !e.target.matches(':focus-visible')) return;
    const b = e.target.getBoundingClientRect();
    light(q.key);
    if (p.tip) showTip(host, b.left + b.width / 2, b.bottom, p.tip(q));
  });
  svg.addEventListener('focusout', () => { light(null); hideTip(host); });
  svg.addEventListener('keydown', (e) => {
    const pins = [...svg.querySelectorAll('.pin')], i = pins.indexOf(e.target), to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: pins.length - 1 }[e.key];
    if (i < 0) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); hideTip(host); if (p.onPick) p.onPick(e.target.dataset.key, e.target); }
    else if (to !== undefined) { e.preventDefault(); pins[clamp(to, 0, pins.length - 1)].focus(); }
  });
  const size = onWidth(host, (w, ht) => { W = w; H = ht; draw(); });
  return {
    update(next) {
      if (!!next.pending !== !!p.pending) hideTip(host);
      p = next;
      // The minutes count down all the time; only what can be seen makes a new picture.
      const now = [p.edge, p.hours, p.title, !!p.pending, Math.floor(p.now / 60), ...p.items.map((x) => x.key + x.color + x.gpus + (x.starting ? 's' : Math.round(x.p50) + '/' + Math.round(x.p80)))].join();
      if (W && H && now !== last) { last = now; draw(); }
    },
    destroy() { size.destroy(); hideTip(host); },
  };
}

export const Pins = island({ create: build });
