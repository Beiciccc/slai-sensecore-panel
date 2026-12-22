/* The refresh button: ask the backend for a round now and wait until its snapshot is there. */

import { post } from './api.js';
import { invalidate } from './app.js';
import { loadSnapshot, renew, state } from './data.js';
import { link } from './api.js';
import { num } from './format.js';
import { toast } from '../parts/toast.js';

export const refreshing = { on: false };

export async function refresh() {
  if (refreshing.on) return;
  refreshing.on = true;
  invalidate();
  const before = state.snap && state.snap.collector ? state.snap.collector.last_cycle_at : null, t0 = Date.now();
  try {
    await post('/api/refresh', undefined, { ms: 20000 });
    for (;;) {
      await loadSnapshot();
      const at = state.snap && state.snap.collector ? state.snap.collector.last_cycle_at : null;
      if ((at && at !== before) || Date.now() - t0 > 45000 || link.down) break;
      await new Promise((r) => setTimeout(r, 1000));
    }
    renew();
  } catch (e) { toast('刷新失败：' + e.message, { kind: 'critical' }); }
  refreshing.on = false;
  invalidate();
}

/* A round of readings of the cards takes minutes; the pages show how far it is. */
export const sampling = { on: false };

export async function sampleNow() {
  if (sampling.on) return;
  sampling.on = true;
  invalidate();
  try {
    const d = await post('/api/gpu/sample');
    toast(d && d.started === false ? '已经在采样了' : '已开始采样，卡多时要几分钟');
  } catch (e) {
    const wait = e.data && e.data.retry_after;
    toast(wait ? `刚采过，${num(wait)} 秒以后可以再采` : '现在不能采样：' + e.message, { kind: 'warning' });
  }
  sampling.on = false;
  await loadSnapshot();
  invalidate();
}
