/* Numbers, times and labels as the interface writes them. */

export const isNum = (v) => typeof v === 'number' && isFinite(v);
export const pad2 = (n) => (n < 10 ? '0' : '') + n;
export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
export const sum = (list, f) => list.reduce((a, x) => a + (f ? f(x) : x || 0), 0);
export const DASH = '—';

/* ---------------------------------------------------------------- numbers */

const plain = [0, 1, 2, 3].map((d) => new Intl.NumberFormat('zh-CN', { maximumFractionDigits: d }));
const fixed = [0, 1, 2, 3].map((d) => new Intl.NumberFormat('zh-CN', { maximumFractionDigits: d, minimumFractionDigits: d }));

/** 1234.5 → "1,234.5", with a real minus sign. `keep` writes the zeros at the end, for columns. */
export function num(v, digits = 0, keep = false) {
  return isNum(v) ? (keep ? fixed : plain)[digits].format(v === 0 ? 0 : v).replace('-', '−') : DASH;
}

/** A percentage without its sign: "63", "7.5" under ten, "<0.1" for a trace. */
export function pct(v, digits) {
  if (!isNum(v)) return DASH;
  if (v > 0 && v < 0.1) return '<0.1';
  return num(v, digits === undefined ? (v < 9.95 && v % 1 ? 1 : 0) : digits);
}
export const pctText = (v, digits) => isNum(v) ? pct(v, digits) + '%' : DASH;

/** GPU hours, watts and the like: three significant figures at most. */
export function brief(v) {
  if (!isNum(v)) return DASH;
  const a = Math.abs(v);
  return num(v, a >= 100 || v % 1 === 0 ? 0 : a >= 10 ? 1 : a >= 1 ? 1 : 2);
}

/** With a real minus sign, and a plus for growth. */
export function signed(v, digits = 0) {
  if (!isNum(v)) return DASH;
  const r = Math.round(v * 10 ** digits) / 10 ** digits;
  return r === 0 ? '0' : (r > 0 ? '+' : '−') + num(Math.abs(r), digits);
}

/* ----------------------------------------------------------------- spans */

/** Minutes as [number, unit], so that the two can be set in different sizes. */
export function spanParts(min) {
  if (!isNum(min)) return [DASH, ''];
  const m = Math.max(0, min);
  if (m < 1) return ['<1', '分钟'];
  if (m < 59.5) return [String(Math.round(m)), '分钟'];
  const hours = m / 60;
  if (hours < 47.5) return [hours < 9.95 ? num(hours, 1) : num(hours), '小时'];
  const days = hours / 24;
  return [days < 9.95 ? num(days, 1) : num(days), '天'];
}
/** The middle one of some values, null when there are none. */
export const median = (list) => { const v = list.filter(isNum).sort((a, b) => a - b), k = v.length >> 1; return !v.length ? null : v.length % 2 ? v[k] : (v[k - 1] + v[k]) / 2; };
export const spanMin = (min) => spanParts(min).filter(Boolean).join(' ');
export const spanSec = (s) => isNum(s) ? spanMin(s / 60) : DASH;

/** "3 小时 12 分", for the places that have room and where the minutes matter. */
export function spanLong(sec) {
  if (!isNum(sec)) return DASH;
  const m = Math.round(Math.max(0, sec) / 60);
  if (m < 1) return '不到 1 分钟';
  if (m < 60) return m + ' 分钟';
  const h = Math.floor(m / 60), r = m % 60;
  if (h < 48) return h + ' 小时' + (r ? ' ' + r + ' 分' : '');
  return Math.floor(h / 24) + ' 天' + (h % 24 ? ' ' + (h % 24) + ' 小时' : '');
}

/* ----------------------------------------------------------------- times */

const date = (t) => new Date(t * 1000);
export const clock = (t) => { if (!isNum(t)) return DASH; const d = date(t); return pad2(d.getHours()) + ':' + pad2(d.getMinutes()); };
export const clockSec = (t) => isNum(t) ? clock(t) + ':' + pad2(date(t).getSeconds()) : DASH;
export const monthDay = (t) => { const d = date(t); return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); };
export const dayOf = (t) => { const d = date(t); return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); };
export const stamp = (t) => isNum(t) ? monthDay(t) + ' ' + clock(t) : DASH;
export const stampFull = (t) => isNum(t) ? dayOf(t) + ' ' + clockSec(t) : DASH;
export const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];
export const weekday = (t) => WEEK[date(t).getDay()];
export const now = () => Date.now() / 1000;

/** Local midnight of the day that holds t. */
export function midnight(t) { const d = date(t); d.setHours(0, 0, 0, 0); return d.getTime() / 1000; }

/** "14:05" today, "昨天 14:05", else "12-19 14:05". */
export function when(t, ref = now()) {
  if (!isNum(t)) return DASH;
  const today = midnight(ref), day = midnight(t);
  return day === today ? clock(t) : day === midnight(today - 43200) ? '昨天 ' + clock(t) : day === midnight(today + 129600) ? '明天 ' + clock(t) : stamp(t);
}

/** The same moment on the platform's own clock, "北京 12:37": the console and the service desk speak of that one. Nothing where the two clocks agree. */
export function beijing(t) {
  if (!isNum(t) || date(t).getTimezoneOffset() === -480) return '';
  const d = new Date((t + 28800) * 1000), day = pad2(d.getUTCMonth() + 1) + '-' + pad2(d.getUTCDate());
  return '北京 ' + (day === monthDay(t) ? '' : day + ' ') + pad2(d.getUTCHours()) + ':' + pad2(d.getUTCMinutes());
}

export function ago(t, ref = now()) {
  if (!isNum(t)) return DASH;
  const s = Math.max(0, ref - t);
  if (s < 5) return '刚刚';
  if (s < 60) return Math.floor(s) + ' 秒前';
  return spanMin(s / 60) + '前';
}

/* ----------------------------------------------------------------- bytes */

export function bytesParts(b) {
  if (!isNum(b)) return [DASH, ''];
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let i = 0, v = b;
  while (Math.abs(v) >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return [num(v, i === 0 || v >= 100 ? 0 : 1), units[i]];
}
export const bytes = (b) => bytesParts(b).filter(Boolean).join(' ');
export const TB = 1024 ** 4;

/** AFS sizes come in steps of 0.1 TB; nothing derived from them is written more finely. */
export function coarseParts(b, scale) {
  if (!isNum(b)) return [DASH, ''];
  if (!(scale >= TB)) return bytesParts(b);
  const tb = Math.round(b / TB * 10) / 10;
  return tb === 0 && b > 0 ? ['<0.1', 'TB'] : [tb.toFixed(1), 'TB'];
}
export const coarse = (b, scale) => coarseParts(b, scale).filter(Boolean).join(' ');

/* ---------------------------------------------------------------- labels */

export const PHASES = {
  running: '在跑', queued: '在排队', starting: '启动中', recovering: '恢复中', stopping: '停止中',
  succeeded: '跑完', failed: '失败', stopped: '停掉', deleted: '已删除', unknown: '未知',
};
export const phaseText = (p) => PHASES[p] || PHASES.unknown;

const QUOTA = { SPOT: '闲时', RESERVED: '标准' };
export const quotaText = (q) => QUOTA[q] || (q && q !== 'UNKNOWN' ? q : '未知');

/** What a job asks for: "1 卡", "MIG ×2", "CPU". */
export function gpuText(j) {
  if (j.gpus > 0) return num(j.gpus) + ' 卡';
  return j.mig > 0 ? 'MIG ×' + j.mig : '0 卡';
}

const WORKER = { running: '在跑', pending: '在等', succeeded: '跑完', failed: '失败', unknown: '未知' };
export const workerText = (p) => p ? WORKER[String(p).toLowerCase()] || p : DASH;

/** Words put together, with a space only where a figure or a Latin letter meets another word: "近 3 天 07x", "近 3 天集群 A", "奖励模型的", "Agent RL 的". */
export const join = (...words) => words.map(String).reduce((a, b) => a + (/^\w/.test(b) && /[\w%\u3400-\u9fff]$/.test(a) || /[\w%]$/.test(a) && /^[\u3400-\u9fff]/.test(b) ? ' ' : '') + b);

/** The part of a list that fits: "甲、乙 等 5 个". */
export function listed(items, most = 3) {
  return items.length <= most ? items.join('、') : items.slice(0, most).join('、') + ' 等 ' + items.length + ' 个';
}
