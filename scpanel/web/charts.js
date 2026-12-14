/* SLAI 算力面板：手写 SVG 图表（折线/面积、柱状、堆叠横条、环形、进度条、迷你趋势线）。
 *
 * 约定：
 * - 颜色一律传 CSS 变量（如 "var(--s1)"），由样式表按浅色/深色切换。
 * - 所有来自数据的文字都用 textContent 写入，不拼 HTML。
 * - 两条及以上序列一定带图例；悬停/键盘聚焦都能看到数值。
 */
(function (global) {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';

  // ------------------------------------------------------------ DOM helpers

  function svgEl(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    if (attrs) {
      for (var k in attrs) {
        if (Object.prototype.hasOwnProperty.call(attrs, k) && attrs[k] !== undefined && attrs[k] !== null) {
          e.setAttribute(k, String(attrs[k]));
        }
      }
    }
    if (parent) parent.appendChild(e);
    return e;
  }

  function htmlEl(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function svgText(parent, x, y, text, attrs) {
    var t = svgEl('text', attrs || {}, parent);
    t.setAttribute('x', x);
    t.setAttribute('y', y);
    t.textContent = String(text);
    return t;
  }

  var measureCtx = null;
  function textWidth(text, px, weight) {
    if (!measureCtx) measureCtx = document.createElement('canvas').getContext('2d');
    measureCtx.font = (weight || 400) + ' ' + (px || 12) + 'px system-ui, -apple-system, "PingFang SC", sans-serif';
    return measureCtx.measureText(String(text)).width;
  }

  function fitText(text, px, maxW) {
    text = String(text);
    if (textWidth(text, px) <= maxW) return text;
    var s = text;
    while (s.length > 1 && textWidth(s + '…', px) > maxW) s = s.slice(0, -1);
    return s + '…';
  }

  function empty(host, title, detail) {
    var box = htmlEl('div', 'empty');
    box.appendChild(htmlEl('div', 'empty-title', title || '暂无数据'));
    if (detail) box.appendChild(htmlEl('div', null, detail));
    host.appendChild(box);
    return box;
  }

  // ----------------------------------------------------------------- tooltip

  var tip = null;

  function tipEl() {
    if (!tip) {
      tip = htmlEl('div', 'viz-tip');
      tip.setAttribute('role', 'tooltip');
      tip.hidden = true;
      document.body.appendChild(tip);
    }
    return tip;
  }

  /* rows: [{value, label, color, key:'line'|'rect'|'none', extra:boolean}] */
  function showTip(clientX, clientY, title, rows) {
    var t = tipEl();
    clear(t);
    if (title) t.appendChild(htmlEl('div', 'viz-tip-title', title));
    (rows || []).forEach(function (r) {
      var row = htmlEl('div', 'viz-tip-row' + (r.extra ? ' is-extra' : ''));
      if (r.color) {
        var key = htmlEl('span', r.key === 'rect' ? 'viz-key-rect' : 'viz-key-line');
        key.style.background = r.color;
        row.appendChild(key);
      } else {
        row.appendChild(htmlEl('span', 'viz-key-none'));
      }
      row.appendChild(htmlEl('span', 'viz-tip-val', r.value));
      if (r.label) row.appendChild(htmlEl('span', 'viz-tip-label', r.label));
      t.appendChild(row);
    });
    t.hidden = false;
    var pad = 14;
    var w = t.offsetWidth, h = t.offsetHeight;
    var vw = window.innerWidth, vh = window.innerHeight;
    var left = clientX + pad;
    if (left + w > vw - 6) left = clientX - pad - w;
    if (left < 6) left = 6;
    var top = clientY + pad;
    if (top + h > vh - 6) top = clientY - pad - h;
    if (top < 6) top = 6;
    t.style.left = Math.round(left) + 'px';
    t.style.top = Math.round(top) + 'px';
  }

  function hideTip() {
    if (tip) tip.hidden = true;
  }

  // ------------------------------------------------------------------ legend

  /* items: [{label, color}], kind: 'line' | 'rect' */
  function legend(items, kind) {
    var box = htmlEl('div', 'viz-legend');
    items.forEach(function (it) {
      var item = htmlEl('span', 'viz-legend-item');
      var key = htmlEl('span', kind === 'line' ? 'viz-key-line' : 'viz-key-rect');
      key.style.background = it.color;
      item.appendChild(key);
      item.appendChild(document.createTextNode(it.label));
      box.appendChild(item);
    });
    return box;
  }

  // -------------------------------------------------------------- data table

  /* columns: [{label, num}], rows: [[cell, ...]] */
  function dataTable(columns, rows) {
    var wrap = htmlEl('div', 'table-wrap');
    if (!rows.length) {
      empty(wrap, '暂无数据');
      return wrap;
    }
    var table = htmlEl('table', 'data');
    var thead = htmlEl('thead');
    var tr = htmlEl('tr');
    columns.forEach(function (c) {
      var th = htmlEl('th', c.num ? 'num' : null, c.label);
      th.setAttribute('scope', 'col');
      tr.appendChild(th);
    });
    thead.appendChild(tr);
    table.appendChild(thead);
    var tbody = htmlEl('tbody');
    rows.forEach(function (r) {
      var row = htmlEl('tr');
      r.forEach(function (cell, i) {
        row.appendChild(htmlEl('td', columns[i] && columns[i].num ? 'num' : null, cell));
      });
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  // ------------------------------------------------------------------ scales

  function niceStep(span, count) {
    var raw = span / Math.max(1, count);
    var mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    var norm = raw / mag;
    var step;
    if (norm <= 1) step = 1;
    else if (norm <= 2) step = 2;
    else if (norm <= 2.5) step = 2.5;
    else if (norm <= 5) step = 5;
    else step = 10;
    return step * mag;
  }

  function yTicks(max, count, integer) {
    if (!(max > 0)) max = integer ? 4 : 1;
    var step = niceStep(max, count || 4);
    if (integer) step = Math.max(1, Math.round(step));
    var top = Math.ceil(max / step - 1e-9) * step;
    var ticks = [];
    for (var v = 0; v <= top + step / 1e6; v += step) ticks.push(Math.round(v * 1e6) / 1e6);
    return { max: top, ticks: ticks };
  }

  var TIME_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800];

  function pad2(n) { return n < 10 ? '0' + n : String(n); }

  function timeTicks(t0, t1, width) {
    var maxTicks = Math.max(2, Math.floor(width / 78));
    var span = Math.max(1, t1 - t0);
    var step = TIME_STEPS[TIME_STEPS.length - 1];
    for (var i = 0; i < TIME_STEPS.length; i++) {
      if (span / TIME_STEPS[i] <= maxTicks) { step = TIME_STEPS[i]; break; }
    }
    var tzo = new Date(t0 * 1000).getTimezoneOffset() * 60;
    var first = Math.ceil((t0 - tzo) / step) * step + tzo;
    var out = [];
    for (var t = first; t <= t1; t += step) {
      var d = new Date(t * 1000);
      var label;
      if (step >= 86400) label = pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
      else if (d.getHours() === 0 && d.getMinutes() === 0 && span > 6 * 3600) label = pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
      else label = pad2(d.getHours()) + ':' + pad2(d.getMinutes());
      out.push({ t: t, label: label });
    }
    return out;
  }

  function defaultTimeTitle(t) {
    var d = new Date(t * 1000);
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtDefault(v) {
    if (v === null || v === undefined || isNaN(v)) return '—';
    var a = Math.abs(v);
    if (a >= 10000) return (v / 1000).toFixed(a >= 100000 ? 0 : 1) + 'K';
    if (a >= 100 || Number.isInteger(v)) return String(Math.round(v));
    return String(Math.round(v * 10) / 10);
  }

  // ------------------------------------------------------- render bookkeeping

  var renderers = typeof WeakMap !== 'undefined' ? new WeakMap() : null;
  var observer = null;
  var resizeTimer = null;
  var pendingHosts = [];

  function remember(host, fn) {
    if (!renderers) return;
    renderers.set(host, fn);
    if (typeof ResizeObserver === 'undefined') return;
    if (!observer) {
      observer = new ResizeObserver(function (entries) {
        entries.forEach(function (en) {
          var w = Math.round(en.contentRect.width);
          if (en.target.__vizWidth !== undefined && Math.abs(en.target.__vizWidth - w) < 2) return;
          if (pendingHosts.indexOf(en.target) < 0) pendingHosts.push(en.target);
        });
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () {
          var hosts = pendingHosts;
          pendingHosts = [];
          hosts.forEach(function (h) {
            var f = renderers.get(h);
            if (f && h.isConnected && h.clientWidth > 0) f();
          });
        }, 120);
      });
    }
    if (!host.__vizObserved) {
      observer.observe(host);
      host.__vizObserved = true;
    }
  }

  function hostWidth(host, fallback) {
    var w = host.clientWidth;
    host.__vizWidth = Math.round(w);
    return w > 0 ? w : (fallback || 600);
  }

  // -------------------------------------------------------------- line chart

  /*
   * opts:
   *   times: [epoch, ...]
   *   series: [{label, color, values: [number|null, ...], area: bool}]
   *   height, yFmt(v), yAxisFmt(v), integer, domain: [t0, t1], yMax (fixed top of the scale)
   *   title(t, i) -> string, extra(i) -> [{label, value}]
   *   endLabels (default true), dots (draw a marker on each point), ariaLabel
   */
  function line(host, opts) {
    function render() { drawLine(host, opts); }
    remember(host, render);
    render();
  }

  function drawLine(host, o) {
    clear(host);
    var times = o.times || [];
    var series = (o.series || []).filter(function (s) { return s; });
    var hasData = times.length > 0 && series.some(function (s) {
      return s.values.some(function (v) { return v !== null && v !== undefined; });
    });
    if (series.length >= 2) host.appendChild(legend(series, 'line'));
    if (!hasData) {
      empty(host, o.emptyTitle || '暂无数据', o.emptyText);
      return;
    }
    var W = hostWidth(host);
    var H = o.height || 220;
    var yFmt = o.yFmt || fmtDefault;
    var yAxisFmt = o.yAxisFmt || fmtDefault;
    var endLabels = o.endLabels !== false;
    var m = { l: 46, r: endLabels ? 58 : 14, t: 10, b: 24 };
    var pw = Math.max(40, W - m.l - m.r), ph = Math.max(40, H - m.t - m.b);

    var t0 = o.domain ? o.domain[0] : times[0];
    var t1 = o.domain ? o.domain[1] : times[times.length - 1];
    if (t1 <= t0) { t0 = t0 - 1800; t1 = t1 + 1800; }
    var maxV = 0;
    series.forEach(function (s) {
      s.values.forEach(function (v) { if (v !== null && v !== undefined && v > maxV) maxV = v; });
    });
    // yMax fixes the top of the scale (for example 100 for percentages).
    var ys = o.yMax ? yTicks(Math.max(o.yMax, maxV), H < 160 ? 3 : 4, o.integer) : yTicks(maxV * 1.05, H < 160 ? 3 : 4, o.integer);
    function X(t) { return m.l + (t - t0) / (t1 - t0) * pw; }
    function Y(v) { return m.t + ph - (v / ys.max) * ph; }

    var svg = svgEl('svg', {
      'class': 'viz', width: W, height: H, viewBox: '0 0 ' + W + ' ' + H,
      role: 'img', 'aria-label': o.ariaLabel || '折线图'
    });

    // grid + y ticks
    ys.ticks.forEach(function (v) {
      var y = Math.round(Y(v)) + 0.5;
      svgEl('line', { 'class': v === 0 ? 'viz-axis' : 'viz-grid', x1: m.l, x2: m.l + pw, y1: y, y2: y }, svg);
      svgText(svg, m.l - 6, y + 4, yAxisFmt(v), { 'text-anchor': 'end' });
    });
    // x ticks
    timeTicks(t0, t1, pw).forEach(function (tk) {
      var x = X(tk.t);
      if (x < m.l - 1 || x > m.l + pw + 1) return;
      svgText(svg, x, m.t + ph + 16, tk.label, { 'text-anchor': 'middle' });
    });

    // gap detection: break a line where samples are missing
    var steps = [];
    for (var i = 1; i < times.length; i++) steps.push(times[i] - times[i - 1]);
    steps.sort(function (a, b) { return a - b; });
    var med = steps.length ? steps[Math.floor(steps.length / 2)] : 0;
    var gapLimit = o.gapSeconds || (med > 0 ? Math.max(med * 3.5, 180) : Infinity);

    series.forEach(function (s) {
      var segs = [], cur = [];
      for (var i = 0; i < times.length; i++) {
        var v = s.values[i];
        var gap = i > 0 && times[i] - times[i - 1] > gapLimit;
        if (v === null || v === undefined || gap) {
          if (cur.length) segs.push(cur);
          cur = [];
        }
        if (v !== null && v !== undefined) cur.push([X(times[i]), Y(v)]);
      }
      if (cur.length) segs.push(cur);
      segs.forEach(function (pts) {
        if (s.area && pts.length > 1) {
          var a = 'M' + pts[0][0].toFixed(1) + ',' + Y(0).toFixed(1);
          pts.forEach(function (p) { a += 'L' + p[0].toFixed(1) + ',' + p[1].toFixed(1); });
          a += 'L' + pts[pts.length - 1][0].toFixed(1) + ',' + Y(0).toFixed(1) + 'Z';
          var area = svgEl('path', { 'class': 'viz-area', d: a }, svg);
          area.style.fill = s.color;
        }
        if (pts.length === 1) {
          var lone = svgEl('circle', { 'class': 'viz-dot', cx: pts[0][0], cy: pts[0][1], r: 4 }, svg);
          lone.style.fill = s.color;
          return;
        }
        var d = '';
        pts.forEach(function (p, j) { d += (j ? 'L' : 'M') + p[0].toFixed(1) + ',' + p[1].toFixed(1); });
        var path = svgEl('path', { 'class': 'viz-line', d: d }, svg);
        path.style.stroke = s.color;
      });
      if (o.dots) {
        for (var k = 0; k < times.length; k++) {
          var vv = s.values[k];
          if (vv === null || vv === undefined) continue;
          var dot = svgEl('circle', { 'class': 'viz-dot', cx: X(times[k]), cy: Y(vv), r: 4 }, svg);
          dot.style.fill = s.color;
        }
      }
    });

    // end labels (value at the right end of each series, skipped when they would collide)
    if (endLabels) {
      var ends = [];
      series.forEach(function (s) {
        for (var i = times.length - 1; i >= 0; i--) {
          var v = s.values[i];
          if (v !== null && v !== undefined) {
            ends.push({ s: s, v: v, x: X(times[i]), y: Y(v) });
            break;
          }
        }
      });
      var placed = [];
      ends.forEach(function (e) {
        if (!o.dots) {
          var dot = svgEl('circle', { 'class': 'viz-dot', cx: e.x, cy: e.y, r: 4 }, svg);
          dot.style.fill = e.s.color;
        }
        var collide = placed.some(function (p) { return Math.abs(p - e.y) < 13; });
        if (collide) return;
        placed.push(e.y);
        var lx = m.l + pw + 8;
        var key = svgEl('line', { x1: lx, x2: lx + 8, y1: e.y, y2: e.y, 'stroke-width': 2, 'stroke-linecap': 'round' }, svg);
        key.style.stroke = e.s.color;
        svgText(svg, lx + 12, e.y + 4, yFmt(e.v), { 'class': 'viz-strong' });
      });
    }

    // hover layer: crosshair snaps to the nearest sample
    var cross = svgEl('line', { 'class': 'viz-cross', y1: m.t, y2: m.t + ph, visibility: 'hidden' }, svg);
    var hoverDots = series.map(function (s) {
      var c = svgEl('circle', { 'class': 'viz-dot', r: 4, visibility: 'hidden' }, svg);
      c.style.fill = s.color;
      return c;
    });
    var hit = svgEl('rect', {
      'class': 'viz-hit', x: m.l, y: m.t, width: pw, height: ph, tabindex: 0,
      'aria-label': (o.ariaLabel || '折线图') + '：用左右方向键查看各时刻数值'
    }, svg);
    var idx = -1;

    function nearest(t) {
      var lo = 0, hi = times.length - 1;
      while (hi - lo > 1) {
        var mid = (lo + hi) >> 1;
        if (times[mid] < t) lo = mid; else hi = mid;
      }
      return Math.abs(times[lo] - t) <= Math.abs(times[hi] - t) ? lo : hi;
    }

    function show(i, clientX, clientY) {
      idx = i;
      var x = X(times[i]);
      cross.setAttribute('x1', x);
      cross.setAttribute('x2', x);
      cross.setAttribute('visibility', 'visible');
      var rows = [];
      series.forEach(function (s, k) {
        var v = s.values[i];
        if (v === null || v === undefined) {
          hoverDots[k].setAttribute('visibility', 'hidden');
          rows.push({ value: '—', label: s.label, color: s.color, key: 'line' });
          return;
        }
        hoverDots[k].setAttribute('cx', x);
        hoverDots[k].setAttribute('cy', Y(v));
        hoverDots[k].setAttribute('visibility', 'visible');
        rows.push({ value: yFmt(v), label: s.label, color: s.color, key: 'line' });
      });
      if (o.extra) {
        (o.extra(i) || []).forEach(function (r) { rows.push({ value: r.value, label: r.label, extra: true }); });
      }
      if (clientX === undefined) {
        var box = svg.getBoundingClientRect();
        clientX = box.left + x;
        clientY = box.top + m.t + 10;
      }
      showTip(clientX, clientY, (o.title || defaultTimeTitle)(times[i], i), rows);
    }

    function hide() {
      cross.setAttribute('visibility', 'hidden');
      hoverDots.forEach(function (c) { c.setAttribute('visibility', 'hidden'); });
      hideTip();
    }

    hit.addEventListener('pointermove', function (ev) {
      var box = svg.getBoundingClientRect();
      var t = t0 + (ev.clientX - box.left - m.l) / pw * (t1 - t0);
      show(nearest(t), ev.clientX, ev.clientY);
    });
    hit.addEventListener('pointerleave', hide);
    hit.addEventListener('focus', function () { show(idx >= 0 ? idx : times.length - 1); });
    hit.addEventListener('blur', hide);
    hit.addEventListener('keydown', function (ev) {
      if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') {
        ev.preventDefault();
        var n = idx < 0 ? times.length - 1 : idx + (ev.key === 'ArrowLeft' ? -1 : 1);
        show(Math.max(0, Math.min(times.length - 1, n)));
      } else if (ev.key === 'Escape') {
        hide();
      }
    });

    host.appendChild(svg);
  }

  // ---------------------------------------------------- columns (histogram)

  function roundedTop(x, y, w, h, r) {
    r = Math.max(0, Math.min(r, w / 2, h));
    return 'M' + x + ',' + (y + h) + 'L' + x + ',' + (y + r) + 'Q' + x + ',' + y + ' ' + (x + r) + ',' + y +
      'L' + (x + w - r) + ',' + y + 'Q' + (x + w) + ',' + y + ' ' + (x + w) + ',' + (y + r) +
      'L' + (x + w) + ',' + (y + h) + 'Z';
  }

  function roundedRight(x, y, w, h, r) {
    r = Math.max(0, Math.min(r, h / 2, w));
    return 'M' + x + ',' + y + 'L' + (x + w - r) + ',' + y + 'Q' + (x + w) + ',' + y + ' ' + (x + w) + ',' + (y + r) +
      'L' + (x + w) + ',' + (y + h - r) + 'Q' + (x + w) + ',' + (y + h) + ' ' + (x + w - r) + ',' + (y + h) +
      'L' + x + ',' + (y + h) + 'Z';
  }

  /*
   * opts: bars: [{label, value, tip: [{label, value}], title}], color, height, yFmt (tooltip value),
   *       capFmt (value printed on each column), valueLabel, ariaLabel, xTitle
   */
  function columns(host, opts) {
    function render() { drawColumns(host, opts); }
    remember(host, render);
    render();
  }

  function drawColumns(host, o) {
    clear(host);
    var bars = o.bars || [];
    if (!bars.length) {
      empty(host, o.emptyTitle || '暂无数据', o.emptyText);
      return;
    }
    var W = hostWidth(host, 360);
    var H = o.height || 170;
    var yFmt = o.yFmt || fmtDefault;
    var m = { l: 34, r: 8, t: 16, b: o.xTitle ? 34 : 22 };
    var pw = Math.max(40, W - m.l - m.r), ph = Math.max(30, H - m.t - m.b);
    var maxV = 0;
    bars.forEach(function (b) { if (b.value > maxV) maxV = b.value; });
    var ys = yTicks(maxV, 3, true);
    var band = pw / bars.length;
    var bw = Math.min(24, Math.max(6, band - 6));
    function Y(v) { return m.t + ph - v / ys.max * ph; }
    // Label every n-th column so neighbouring labels never touch. The canvas measurement
    // does not apply tabular figures, hence the extra slack.
    var widest = 0;
    bars.forEach(function (b) { widest = Math.max(widest, textWidth(b.label, 11)); });
    var every = Math.max(1, Math.ceil((widest + 8) / band));
    var labelMax = band * every - 6;

    var svg = svgEl('svg', {
      'class': 'viz', width: W, height: H, viewBox: '0 0 ' + W + ' ' + H,
      role: 'img', 'aria-label': o.ariaLabel || '柱状图'
    });
    ys.ticks.forEach(function (v) {
      var y = Math.round(Y(v)) + 0.5;
      svgEl('line', { 'class': v === 0 ? 'viz-axis' : 'viz-grid', x1: m.l, x2: m.l + pw, y1: y, y2: y }, svg);
      svgText(svg, m.l - 6, y + 4, fmtDefault(v), { 'text-anchor': 'end' });
    });
    var marks = [];
    bars.forEach(function (b, i) {
      var cx = m.l + band * i + band / 2;
      var x = cx - bw / 2;
      var h = b.value > 0 ? Math.max(2, b.value / ys.max * ph) : 0;
      var y = m.t + ph - h;
      var mark = null;
      if (h > 0) {
        mark = svgEl('path', { 'class': 'viz-bar', d: roundedTop(x, y, bw, h, 4) }, svg);
        mark.style.fill = o.color || 'var(--s1)';
        svgText(svg, cx, y - 4, (o.capFmt || fmtDefault)(b.value), { 'text-anchor': 'middle', 'class': 'viz-strong' });
      }
      marks.push(mark);
      if (i % every === 0 && b.label) svgText(svg, cx, m.t + ph + 14, fitText(b.label, 11, labelMax), { 'text-anchor': 'middle' });
    });
    if (o.xTitle) svgText(svg, m.l + pw / 2, H - 4, o.xTitle, { 'text-anchor': 'middle' });

    bars.forEach(function (b, i) {
      var hit = svgEl('rect', {
        'class': 'viz-hit', x: m.l + band * i, y: m.t, width: band, height: ph + 4, tabindex: 0,
        'aria-label': b.label + '：' + yFmt(b.value)
      }, svg);
      function on(ev) {
        marks.forEach(function (mk, j) { if (mk) mk.classList.toggle('is-dim', j !== i); });
        var box = svg.getBoundingClientRect();
        var cx = ev && ev.clientX !== undefined ? ev.clientX : box.left + m.l + band * (i + 0.5);
        var cy = ev && ev.clientY !== undefined ? ev.clientY : box.top + m.t;
        var rows = [{ value: yFmt(b.value), label: o.valueLabel || '', color: o.color || 'var(--s1)', key: 'rect' }];
        (b.tip || []).forEach(function (r) { rows.push({ value: r.value, label: r.label, extra: true }); });
        showTip(cx, cy, b.title || b.label, rows);
      }
      function off() {
        marks.forEach(function (mk) { if (mk) mk.classList.remove('is-dim'); });
        hideTip();
      }
      hit.addEventListener('pointermove', on);
      hit.addEventListener('pointerleave', off);
      hit.addEventListener('focus', function () { on(); });
      hit.addEventListener('blur', off);
    });
    host.appendChild(svg);
  }

  // ------------------------------------------------- stacked horizontal bars

  /*
   * opts:
   *   series: [{label, color}]
   *   rows: [{label, sub, highlight, values: [number...], key}]
   *   fmt(v) -> string (value), totalFmt(total, row) -> string
   *   onClick(row), ariaLabel, maxRows, labelWidth
   */
  function hbars(host, opts) {
    function render() { drawHbars(host, opts); }
    remember(host, render);
    render();
  }

  function drawHbars(host, o) {
    clear(host);
    var series = o.series || [];
    var rows = o.rows || [];
    if (series.length >= 2) host.appendChild(legend(series, 'rect'));
    if (!rows.length) {
      empty(host, o.emptyTitle || '暂无数据', o.emptyText);
      return;
    }
    var fmt = o.fmt || fmtDefault;
    var totalFmt = o.totalFmt || function (t) { return fmt(t); };
    var W = hostWidth(host, 360);
    var rowH = o.rowHeight || (rows.some(function (r) { return r.sub; }) ? 34 : 28);
    var barH = Math.min(16, rowH - 10);
    var labelW = o.labelWidth || Math.min(Math.max(70, W * 0.34), Math.max.apply(null, rows.map(function (r) {
      return Math.max(textWidth(r.label, 12, r.highlight ? 700 : 400), r.sub ? textWidth(r.sub, 10.5) : 0);
    })) + 12);
    var totals = rows.map(function (r) { return r.values.reduce(function (a, b) { return a + (b || 0); }, 0); });
    var maxT = Math.max.apply(null, totals.concat([0]));
    var totalW = Math.max.apply(null, rows.map(function (r, i) { return textWidth(totalFmt(totals[i], r), 11.5); })) + 10;
    var m = { l: labelW, r: totalW + 4, t: 4, b: 4 };
    var pw = Math.max(30, W - m.l - m.r);
    var H = m.t + rows.length * rowH + m.b;
    function L(v) { return maxT > 0 ? v / maxT * pw : 0; }

    var svg = svgEl('svg', {
      'class': 'viz', width: W, height: H, viewBox: '0 0 ' + W + ' ' + H,
      role: 'img', 'aria-label': o.ariaLabel || '条形图'
    });
    svgEl('line', { 'class': 'viz-axis', x1: m.l + 0.5, x2: m.l + 0.5, y1: m.t, y2: H - m.b }, svg);

    rows.forEach(function (r, i) {
      var top = m.t + i * rowH;
      var cy = top + rowH / 2;
      if (r.highlight) svgEl('rect', { 'class': 'viz-rowbg', x: 0, y: top + 1, width: W, height: rowH - 2, rx: 4 }, svg);
      var lab = svgText(svg, 4, r.sub ? cy - 2 : cy + 4, fitText(r.label, 12, labelW - 10), {
        'class': 'viz-row-label' + (r.highlight ? ' is-hl' : '')
      });
      if (r.label.length && lab.textContent !== r.label) {
        var title = svgEl('title', null, lab);
        title.textContent = r.label;
      }
      if (r.sub) svgText(svg, 4, cy + 11, fitText(r.sub, 10.5, labelW - 10), { 'class': 'viz-row-sub' });

      var x = m.l + 1;
      var y = cy - barH / 2;
      var nz = [];
      r.values.forEach(function (v, k) { if (v > 0) nz.push(k); });
      var lastK = nz.length ? nz[nz.length - 1] : -1;
      var segs = [];
      r.values.forEach(function (v, k) {
        if (!(v > 0)) return;
        var w = L(v);
        var gap = k === lastK ? 0 : 2;
        var drawW = Math.max(1, w - gap);
        var seg;
        if (k === lastK) seg = svgEl('path', { 'class': 'viz-bar', d: roundedRight(x, y, drawW, barH, 4) }, svg);
        else seg = svgEl('rect', { 'class': 'viz-bar', x: x, y: y, width: drawW, height: barH }, svg);
        seg.style.fill = series[k] ? series[k].color : 'var(--s1)';
        segs.push({ k: k, x: x, w: w, el: seg });
        x += w;
      });
      svgText(svg, x + 6, cy + 4, totalFmt(totals[i], r), { 'class': 'viz-strong' });

      // hit area: the whole row band (bigger than the bar itself)
      var hit = svgEl('rect', {
        'class': 'viz-hit' + (o.onClick ? ' is-click' : ''), x: 0, y: top, width: W, height: rowH, tabindex: 0,
        'aria-label': r.label + '：' + series.map(function (s, k) { return s.label + ' ' + fmt(r.values[k] || 0); }).join('，')
      }, svg);
      function on(ev) {
        var tipRows = series.map(function (s, k) {
          return { value: fmt(r.values[k] || 0), label: s.label, color: s.color, key: 'rect' };
        });
        if (series.length > 1) tipRows.push({ value: totalFmt(totals[i], r), label: '合计', extra: true });
        (r.tip || []).forEach(function (t) { tipRows.push({ value: t.value, label: t.label, extra: true }); });
        var box = svg.getBoundingClientRect();
        var cx = ev && ev.clientX !== undefined ? ev.clientX : box.left + m.l + 20;
        var cyy = ev && ev.clientY !== undefined ? ev.clientY : box.top + cy;
        segs.forEach(function (sg) { sg.el.classList.remove('is-dim'); });
        showTip(cx, cyy, r.tipTitle || r.label, tipRows);
      }
      hit.addEventListener('pointermove', on);
      hit.addEventListener('pointerleave', hideTip);
      hit.addEventListener('focus', function () { on(); });
      hit.addEventListener('blur', hideTip);
      if (o.onClick) {
        hit.addEventListener('click', function () { hideTip(); o.onClick(r); });
        hit.addEventListener('keydown', function (ev) {
          if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); hideTip(); o.onClick(r); }
        });
      }
    });
    host.appendChild(svg);
  }

  // -------------------------------------------------------------------- ring

  /* opts: value, max, size, stroke, color, text, ariaLabel */
  function ring(host, o) {
    clear(host);
    var size = o.size || 52, sw = o.stroke || 6;
    var r = (size - sw) / 2, c = 2 * Math.PI * r;
    var frac = o.max > 0 ? Math.max(0, Math.min(1, o.value / o.max)) : 0;
    var svg = svgEl('svg', {
      'class': 'viz', width: size, height: size, viewBox: '0 0 ' + size + ' ' + size,
      role: 'img', 'aria-label': o.ariaLabel || ''
    });
    svgEl('circle', { 'class': 'ring-track', cx: size / 2, cy: size / 2, r: r, 'stroke-width': sw }, svg);
    if (frac > 0) {
      var arc = svgEl('circle', {
        'class': 'ring-fill', cx: size / 2, cy: size / 2, r: r, 'stroke-width': sw,
        'stroke-dasharray': (c * frac).toFixed(2) + ' ' + c.toFixed(2),
        transform: 'rotate(-90 ' + size / 2 + ' ' + size / 2 + ')'
      }, svg);
      arc.style.stroke = o.color || 'var(--s1)';
    }
    if (o.text) svgText(svg, size / 2, size / 2 + 4, o.text, { 'text-anchor': 'middle', 'class': 'ring-text' });
    host.appendChild(svg);
    return svg;
  }

  // ------------------------------------------------------------------- meter

  /* opts: value, max, level: '' | 'warn' | 'error', thin, ariaLabel, valueText */
  function meter(o) {
    var box = htmlEl('div', 'meter' + (o.level ? ' lv-' + o.level : '') + (o.thin ? ' meter-thin' : ''));
    box.setAttribute('role', 'meter');
    box.setAttribute('aria-valuemin', '0');
    box.setAttribute('aria-valuemax', String(o.max || 100));
    box.setAttribute('aria-valuenow', String(o.value || 0));
    if (o.valueText) box.setAttribute('aria-valuetext', o.valueText);
    if (o.ariaLabel) box.setAttribute('aria-label', o.ariaLabel);
    var frac = o.max > 0 ? Math.max(0, Math.min(1, (o.value || 0) / o.max)) : 0;
    var fill = htmlEl('div', 'meter-fill');
    fill.style.width = (frac * 100).toFixed(2) + '%';
    box.appendChild(fill);
    return box;
  }

  // --------------------------------------------------------------- sparkline

  /* values: [number|null], de-emphasis line with the latest point in the accent colour */
  function spark(host, values, o) {
    clear(host);
    o = o || {};
    var pts = [];
    values.forEach(function (v, i) { if (v !== null && v !== undefined) pts.push([i, v]); });
    if (pts.length < 2) return;
    var W = o.width || 84, H = o.height || 30, pad = 5;
    var maxV = Math.max.apply(null, pts.map(function (p) { return p[1]; }));
    var minV = Math.min.apply(null, pts.map(function (p) { return p[1]; }));
    if (maxV === minV) { maxV += 1; minV = Math.max(0, minV - 1); }
    var n = values.length - 1 || 1;
    function X(i) { return pad + i / n * (W - 2 * pad); }
    function Y(v) { return pad + (1 - (v - minV) / (maxV - minV)) * (H - 2 * pad); }
    var svg = svgEl('svg', { 'class': 'spark', width: W, height: H, viewBox: '0 0 ' + W + ' ' + H, 'aria-hidden': 'true' });
    var d = '';
    pts.forEach(function (p, j) { d += (j ? 'L' : 'M') + X(p[0]).toFixed(1) + ',' + Y(p[1]).toFixed(1); });
    svgEl('path', { 'class': 'spark-line', d: d }, svg);
    var last = pts[pts.length - 1];
    var dot = svgEl('circle', { 'class': 'spark-dot', cx: X(last[0]), cy: Y(last[1]), r: 4 }, svg);
    dot.style.fill = o.color || 'var(--s1)';
    host.appendChild(svg);
  }

  global.Charts = {
    line: line,
    columns: columns,
    hbars: hbars,
    ring: ring,
    meter: meter,
    spark: spark,
    legend: legend,
    dataTable: dataTable,
    showTip: showTip,
    hideTip: hideTip,
    textWidth: textWidth,
    empty: empty
  };
})(window);
