"""Background collection: polls sco, keeps the store current, builds snapshots, detects events."""

import concurrent.futures as cf
import logging
import os
import threading
import time

from . import aoss as aoss_mod
from . import config as config_mod
from . import gpu as gpu_mod
from . import metrics, model
from .sco import UNSUPPORTED_TTY, ScoError, tty_supported

log = logging.getLogger("scpanel.collector")

SOURCE_NAMES = ("jobs_active", "jobs_recent", "cci", "afs")
SOURCE_LABELS = {"jobs_active": "活跃任务", "jobs_recent": "新任务", "cci": "CCI 应用", "afs": "AFS 存储"}
QUOTA_CN = {"SPOT": "闲时", "RESERVED": "标准"}
MAX_DESCRIBE = 40
INCREMENTAL_OVERLAP = 300
RECENT_LIMIT = 300
SNAPSHOT_EVENTS = 50
PRUNE_EVERY = 3600
VOLUME_PROBE_EVERY = 3600
BACKFILL_RETRY = 300
BACKFILL_MAX_PAGES = 100
DAY = 86400.0
# The backfill reaches this far before the 24-hour window, so jobs created earlier that
# ran or ended inside the window are counted too.
BACKFILL_LOOKBACK = DAY


def _new_source():
    return {"ok": None, "updated_at": None, "latency_ms": None, "error": None, "error_kind": None,
            "count": None, "stale": False, "enabled": True, "fails": 0}


def _timed(fn):
    t0 = time.time()
    value = fn()
    return value, int((time.time() - t0) * 1000)


def _minutes(seconds):
    return int(round((seconds or 0) / 60.0))


def _job_label(j):
    disp = j.get("display_name") or ""
    return "%s（%s）" % (disp, j["name"]) if disp and disp != j["name"] else j["name"]


def backfill_span(cfg):
    """Seconds of history the backfill fetches: the snapshot window plus one day."""
    return max(24, cfg["history_hours"]) * 3600 + BACKFILL_LOOKBACK


def long_gap(cfg):
    """A pause longer than this counts as a gap (panel closed, computer asleep, sco unreachable)."""
    return max(3600, 10 * cfg["poll_seconds"])


class Collector:
    def __init__(self, cfg_store, store, sco, notifier=None, demo=False, clock=time.time, data_dir=None,
                 aoss_opener=None):
        self.cfg_store = cfg_store
        self.store = store
        self.sco = sco
        self.notifier = notifier
        self.demo = demo
        self.clock = clock
        self._lock = threading.RLock()
        self._cycle_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._pool = cf.ThreadPoolExecutor(max_workers=4, thread_name_prefix="sco")
        self._pending = {}
        self._snapshot = None
        self._backfill_thread = None
        self._backfill_retry_at = 0.0
        self._ctx = None
        self.stats = {"cycles": 0, "cycle_ms": None, "last_cycle_at": None, "described": 0,
                      "deleted": 0, "describe_failed": 0, "vanished_pending": 0}
        # GPU figures of my running nodes, sampled in rounds on a thread of its own so a slow
        # round never holds up the regular collection.
        self.gpu = gpu_mod.GpuSampler(cfg_store, store, sco, clock=clock, emit=self._emit,
                                      on_round=self.rebuild_snapshot)
        # AOSS bucket usage, scanned rarely on a thread of its own (each request counts against
        # the tenant's monthly budget). The demo answers from a synthetic world, without keys.
        credentials = None
        if demo:
            from .demo import FakeAossOpener, demo_aoss_credentials
            aoss_opener = aoss_opener or FakeAossOpener(clock=clock)
            credentials = demo_aoss_credentials
        self.aoss = aoss_mod.AossScanner(cfg_store, store, data_dir=data_dir, clock=clock, opener=aoss_opener,
                                         credentials=credentials, on_scan=self.rebuild_snapshot, demo=demo)
        self._reset_state()

    def _reset_state(self):
        self.sources = {n: _new_source() for n in SOURCE_NAMES}
        self.sources["jobs_recent"]["backfill"] = {"done": False, "pages": 0, "jobs": 0}
        self._source_alerted = set()
        self._active = None
        self._extra_active = {}
        self._cci_apps = []
        self._afs_row = None
        self._next_cci = 0.0
        self._next_afs = 0.0
        self._last_prune = 0.0
        self._last_volume_probe = 0.0
        self._afs_fired = False
        self._gap_synced_at = None
        self._reset_baseline()

    def _reset_baseline(self):
        self._baseline = False
        self._baseline_at = None
        self._observed_at = None
        self._phases = {}
        self._queue_long = set()
        self._idle_since = None
        self._idle_fired = False

    # ------------------------------------------------------------ lifecycle

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="collector", daemon=True)
            self._thread.start()
            self.gpu.start()
            self.aoss.start()

    def stop(self):
        """Stop collecting: kill running sco calls, drop queued ones, return quickly."""
        self._stop.set()
        self._wake.set()
        self.gpu.stop(join=False)
        self.aoss.stop(join=False)
        kill_all = getattr(self.sco, "kill_all", None)
        if kill_all is not None:
            kill_all()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self.gpu.stop()
        self.aoss.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def wake(self):
        self._wake.set()
        self.aoss.wake()  # only looks again whether a scan is due (settings may have changed)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.run_cycle()
            except Exception:
                log.exception("collection cycle failed")
            self._wake.wait(timeout=self.cfg_store.get()["poll_seconds"])
            self._wake.clear()

    def snapshot(self):
        with self._lock:
            snap = self._snapshot
        if snap is None:
            cfg = self.cfg_store.get()
            now = self.clock()
            snap = self._assemble(cfg, now, *self._gather(cfg, now))
        return snap

    def rebuild_snapshot(self):
        """Assemble the snapshot again without calling sco (after a GPU round finished).

        Skipped while a collection round runs: that round ends with a fresh snapshot anyway."""
        if self._snapshot is None or not self._cycle_lock.acquire(blocking=False):
            return
        try:
            cfg = self.cfg_store.get()
            now = self.clock()
            snap = self._assemble(cfg, now, *self._gather(cfg, now))
            with self._lock:
                self._snapshot = snap
        finally:
            self._cycle_lock.release()

    # --------------------------------------------------------------- cycle

    def _check_context(self, cfg):
        ctx = (cfg["workspace"], cfg["user_name"])
        if self._ctx == ctx:
            return
        if self._ctx is not None:
            # First, so a GPU round of the old account that is still running drops its results
            # instead of saving them after the tables below were cleared.
            self.gpu.reset(forget_saved=True)
        stored_ws = self.store.kv_get("workspace")
        stored_user = self.store.kv_get("user_name")
        if stored_ws is not None and stored_ws != cfg["workspace"]:
            log.info("workspace changed; clearing cached jobs")
            self.store.reset_workspace_data()
        elif stored_user is not None and stored_user != cfg["user_name"]:
            # The GPU figures are those of the previous account's nodes (also when the
            # account was changed while the panel was not running).
            log.info("account changed; clearing GPU samples")
            self.store.reset_gpu_data()
        self.store.kv_set("workspace", cfg["workspace"])
        self.store.kv_set("user_name", cfg["user_name"])
        if self._ctx is not None and self._ctx[0] != ctx[0]:
            with self._lock:
                self._reset_state()
        self._reset_baseline()
        self._afs_fired = bool(self.store.kv_get("ws:afs_high_fired", False))
        self._ctx = ctx

    def run_cycle(self, backfill="thread"):
        """Run one collection round. ``backfill`` is "thread", "sync" or "skip"."""
        with self._cycle_lock:
            t0 = time.time()
            now = self.clock()
            cfg = self.cfg_store.get()
            self.sco.configure(cfg["sco_path"], cfg["profile"])
            if cfg["workspace"]:
                self._check_context(cfg)
                self._collect(cfg, now, backfill)
                cfg = self.cfg_store.get()  # the collect step may have filled in the AFS volume
            active, window, jobs, afs = self._gather(cfg, now)
            if cfg["workspace"] and not self._stop.is_set():
                if self.sources["jobs_active"]["ok"]:
                    self.store.add_history(metrics.history_point(
                        jobs, cfg["user_name"], now, afs["used_bytes"] if afs else None))
                    self._detect_events(cfg, now, jobs, afs)
                    self.gpu.update_jobs(cfg, active, now)
                if now - self._last_prune >= PRUNE_EVERY:
                    self._last_prune = now
                    self.store.prune(now - cfg["retention_days"] * DAY,
                                     detail_cutoff=now - gpu_mod.DETAIL_RETENTION)
            self.stats["cycles"] += 1
            self.stats["cycle_ms"] = int((time.time() - t0) * 1000)
            self.stats["last_cycle_at"] = now
            snap = self._assemble(cfg, now, active, window, jobs, afs)
            with self._lock:
                self._snapshot = snap
            return snap

    def _collect(self, cfg, now, backfill):
        ws, me = cfg["workspace"], cfg["user_name"]
        afs_dir = config_mod.effective_afs_dir(cfg)
        want_volume = not cfg["afs_volume_id"] and bool(me) and bool(afs_dir)
        found_volume = []

        def normalize_all(raw):
            if want_volume and not found_volume:
                vid = model.find_afs_volume(raw, me, afs_dir)
                if vid:
                    found_volume.append(vid)
            return [model.normalize_job(r, me, now) for r in raw]

        self._check_afs_target(cfg["afs_volume_id"], afs_dir)

        watermark = self.store.kv_get("ws:watermark")
        synced_at = self.store.kv_get("ws:synced_at")
        if (watermark and synced_at and now - synced_at > long_gap(cfg)
                and synced_at != self._gap_synced_at):
            # The list of new jobs has not been fetched for a long time (the panel was closed,
            # the computer slept, or this list kept failing). Refill history in the background
            # instead of making one round fetch everything created since the old watermark,
            # and continue the incremental list from now. Done once per gap: if the list keeps
            # failing, later rounds keep the new starting point and the backfill state.
            # The event baseline is handled separately (see _detect_events).
            self._gap_synced_at = synced_at
            self.store.kv_set("ws:backfill_done", None)
            if synced_at < now - backfill_span(cfg):
                self.store.kv_set("ws:coverage_from", None)  # the refill will not reach the gap
            with self._lock:
                self.sources["jobs_recent"]["backfill"] = {"done": False, "pages": 0, "jobs": 0}
            watermark = now - INCREMENTAL_OVERLAP
            self.store.kv_set("ws:watermark", watermark)
        after = (watermark - INCREMENTAL_OVERLAP) if watermark else now - 2 * INCREMENTAL_OVERLAP
        tasks = {
            "jobs_active": lambda: normalize_all(self.sco.list_active_jobs(ws)),
            "jobs_recent": lambda: normalize_all(self.sco.list_jobs(ws, created_after=after)),
        }
        if now >= self._next_cci:
            tasks["cci"] = lambda: self.sco.list_cci_apps(ws, me)
        vol = cfg["afs_volume_id"]
        self.sources["afs"]["enabled"] = bool(vol and afs_dir)
        if vol and afs_dir and now >= self._next_afs:
            tasks["afs"] = lambda: self.sco.afs_dir_quota(vol, afs_dir)

        timeout = max(90, cfg["poll_seconds"] * 3)
        results = self._run_sources(tasks, timeout)
        if self._stop.is_set():
            return

        recent_jobs = []
        value, err, ms = results.get("jobs_recent", (None, None, None))
        if "jobs_recent" in results:
            if err is None:
                recent_jobs = value
                self.store.upsert_jobs(recent_jobs, seen=now)
                newest = max([j["created"] for j in recent_jobs if j.get("created")] or [0])
                if newest > (watermark or 0):
                    self.store.kv_set("ws:watermark", newest)
                elif not watermark:
                    self.store.kv_set("ws:watermark", now - INCREMENTAL_OVERLAP)
                self.store.kv_set("ws:synced_at", now)
                self._source_ok(cfg, now, "jobs_recent", ms, len(recent_jobs))
            else:
                self._source_fail(cfg, now, "jobs_recent", err)

        value, err, ms = results.get("jobs_active", (None, None, None))
        if "jobs_active" in results:
            if err is None:
                self.store.upsert_jobs(value, seen=now)
                with self._lock:
                    self._active = value
                    self._extra_active = {}
                self._source_ok(cfg, now, "jobs_active", ms, len(value))
                self._resolve_vanished(cfg, now, value, recent_jobs)
            else:
                self._source_fail(cfg, now, "jobs_active", err)

        if "cci" in results:
            value, err, ms = results["cci"]
            if err is None:
                with self._lock:
                    self._cci_apps = value
                self._next_cci = now + cfg["cci_poll_seconds"]
                self._source_ok(cfg, now, "cci", ms, len(value))
            else:
                self._source_fail(cfg, now, "cci", err)

        if "afs" in results:
            self._apply_afs(cfg, now, afs_dir, *results["afs"])

        if want_volume and not found_volume and now - self._last_volume_probe >= VOLUME_PROBE_EVERY:
            self._last_volume_probe = now
            try:
                normalize_all(self.sco.list_jobs(ws, user_name=me, page_size=20, max_pages=1))
            except ScoError as e:
                log.info("volume probe failed: %s", e.kind)
        if found_volume:
            self._adopt_volume(cfg, now, found_volume[0], fetch_now=True)

        self._maybe_backfill(cfg, now, backfill)

    def _run_sources(self, tasks, timeout):
        futures = {}
        for name, fn in tasks.items():
            prev = self._pending.get(name)
            if prev is not None and not prev.done():
                continue
            futures[name] = self._pool.submit(_timed, fn)
        if not futures:
            return {}
        _, not_done = cf.wait(list(futures.values()), timeout=timeout)
        results = {}
        for name, fut in futures.items():
            if fut in not_done:
                self._pending[name] = fut
                results[name] = (None, ScoError("timeout", "本轮采集超时"), None)
                continue
            self._pending.pop(name, None)
            try:
                value, ms = fut.result()
                results[name] = (value, None, ms)
            except ScoError as e:
                results[name] = (None, e, None)
            except cf.CancelledError:
                results[name] = (None, ScoError("server", "面板正在退出"), None)
            except Exception as e:  # keep one broken source from stopping the others
                log.exception("source %s crashed", name)
                results[name] = (None, ScoError("server", "内部错误：%s" % type(e).__name__), None)
        return results

    def _resolve_vanished(self, cfg, now, active_jobs, recent_jobs):
        """Describe jobs that left the active list to learn their final state."""
        ws, me = cfg["workspace"], cfg["user_name"]
        current = {model.job_key(j) for j in active_jobs}
        settled = {model.job_key(j) for j in recent_jobs if not model.is_active(j)}
        candidates = [(key, name, user) for key, (name, user) in self.store.active_runs().items()
                      if key not in current and key not in settled]
        candidates.sort(key=lambda c: (c[2] != me, c[1], c[0]))
        batch = candidates[:MAX_DESCRIBE]
        self.stats["vanished_pending"] = max(0, len(candidates) - len(batch))
        if not batch:
            return

        def describe(key, name):
            try:
                job = model.normalize_job(self.sco.describe_job(ws, name), me, now)
            except ScoError as e:
                if e.kind != "not_found":
                    raise
                job = None
            stored = self.store.get_run(key)
            if job is not None and stored is not None and model.same_run(job, stored[0]):
                job["uid"] = stored[0].get("uid") or ""
                return [job]
            # The stored run is gone. A job of the same name, if any, is a newer run.
            out = []
            if stored is not None:
                out.append(model.mark_deleted(stored[0], now, stored[1]))
            if job is not None:
                out.append(job)
            return out

        futures = {self._pool.submit(describe, key, name): key for key, name, _ in batch}
        done, not_done = cf.wait(list(futures), timeout=max(60, cfg["poll_seconds"] * 2))
        resolved = []
        for fut in done:
            try:
                jobs = fut.result()
            except ScoError as e:
                self.stats["describe_failed"] += 1
                log.info("describe failed (%s)", e.kind)
                continue
            except cf.CancelledError:
                continue
            if not jobs:
                continue
            resolved.extend(jobs)
            self.stats["described"] += 1
            if any(j["phase"] == "deleted" for j in jobs):
                self.stats["deleted"] += 1
        self.stats["describe_failed"] += len(not_done)
        self.store.upsert_jobs(resolved, seen=now)
        # Jobs still active per describe (e.g. states outside the list filter) count as active.
        with self._lock:
            for job in resolved:
                if model.is_active(job):
                    self._extra_active[model.job_key(job)] = job

    def _check_afs_target(self, volume, afs_dir):
        """Forget AFS usage samples when the volume or directory being measured changes."""
        target = [volume or "", afs_dir or ""]
        prev = self.store.kv_get("ws:afs_target")
        if prev == target:
            return
        self.store.kv_set("ws:afs_target", target)
        if not prev or not prev[0]:
            return  # nothing was measured before
        log.info("AFS volume or directory changed; clearing usage samples")
        self.store.clear_afs_samples()
        with self._lock:
            self._afs_row = None
        self._next_afs = 0.0

    def _apply_afs(self, cfg, now, afs_dir, value, err, ms):
        if err is not None:
            self._source_fail(cfg, now, "afs", err)
            return
        row = next((r for r in value if r.get("dir") == afs_dir), value[0] if value else None)
        with self._lock:
            self._afs_row = row
        if row:
            self.store.add_afs_sample(now, row.get("used_bytes"), row.get("quota_bytes"))
        self._next_afs = now + cfg["afs_poll_seconds"]
        self._source_ok(cfg, now, "afs", ms, len(value))

    def _adopt_volume(self, cfg, now, volume_id, fetch_now=False):
        try:
            new_cfg = self.cfg_store.update({"afs_volume_id": volume_id})
        except config_mod.ConfigError:
            return
        self._emit(cfg, now, "afs_detected", "info", "已自动识别 AFS 存储卷",
                   "根据你的任务挂载信息找到了存储卷，开始显示存储用量。", notify=False)
        self.sources["afs"]["enabled"] = True
        if not fetch_now:
            self._next_afs = 0.0
            self.wake()
            return
        afs_dir = config_mod.effective_afs_dir(new_cfg)
        try:
            value, ms = _timed(lambda: self.sco.afs_dir_quota(volume_id, afs_dir))
            self._apply_afs(new_cfg, now, afs_dir, value, None, ms)
        except ScoError as e:
            self._apply_afs(new_cfg, now, afs_dir, None, e, None)

    def _maybe_backfill(self, cfg, now, mode):
        done = self.store.kv_get("ws:backfill_done")
        if done:
            with self._lock:
                if not self.sources["jobs_recent"]["backfill"].get("done"):
                    info = done if isinstance(done, dict) else {}
                    self.sources["jobs_recent"]["backfill"] = {
                        "done": True, "pages": info.get("pages", 0), "jobs": info.get("jobs", 0)}
            return
        if mode == "skip":
            return
        if self._backfill_thread is not None and self._backfill_thread.is_alive():
            return
        if now < self._backfill_retry_at:
            return
        if mode == "sync":
            self._backfill(cfg, now)
        else:
            self._backfill_thread = threading.Thread(target=self._backfill, args=(cfg, now),
                                                     name="backfill", daemon=True)
            self._backfill_thread.start()

    def _backfill(self, cfg, now):
        ws, me = cfg["workspace"], cfg["user_name"]
        afs_dir = config_mod.effective_afs_dir(cfg)
        progress = {"done": False, "pages": 0, "jobs": 0}
        found = []
        oldest = []
        created_after = now - backfill_span(cfg)

        def on_page(pages, items):
            if self._ctx is None or self._ctx[0] != ws or self._stop.is_set():
                raise ScoError("server", "backfill cancelled")
            if not cfg["afs_volume_id"] and not found:
                vid = model.find_afs_volume(items, me, afs_dir)
                if vid:
                    found.append(vid)
            jobs = [model.normalize_job(r, me, now) for r in items]
            self.store.upsert_jobs(jobs, seen=self.clock())
            created = [j["created"] for j in jobs if j.get("created")]
            if created:
                oldest[:] = [min(created + oldest)]
            progress["pages"] = pages
            progress["jobs"] += len(jobs)
            with self._lock:
                self.sources["jobs_recent"]["backfill"] = dict(progress)

        try:
            self.sco.list_jobs(ws, created_after=created_after, on_page=on_page, keep=False,
                               max_pages=BACKFILL_MAX_PAGES)
        except ScoError as e:
            self._backfill_retry_at = self.clock() + BACKFILL_RETRY
            progress["error"] = e.message
            with self._lock:
                self.sources["jobs_recent"]["backfill"] = dict(progress)
            log.warning("backfill failed: %s", e.kind)
            return
        progress["done"] = True
        if progress["pages"] >= BACKFILL_MAX_PAGES and oldest:
            covered = max(created_after, oldest[0])  # stopped at the page limit
        else:
            prev = self.store.kv_get("ws:coverage_from")
            covered = created_after if prev is None else min(prev, created_after)
        self.store.kv_set("ws:coverage_from", covered)
        self.store.kv_set("ws:backfill_done", {"t": now, "pages": progress["pages"], "jobs": progress["jobs"]})
        with self._lock:
            self.sources["jobs_recent"]["backfill"] = dict(progress)
        if found and not self.cfg_store.get()["afs_volume_id"]:
            self._adopt_volume(cfg, self.clock(), found[0])
        if threading.current_thread() is self._backfill_thread:
            self.wake()

    # ------------------------------------------------------- source state

    def _source_ok(self, cfg, now, name, ms, count):
        with self._lock:
            s = self.sources[name]
            s.update(ok=True, updated_at=now, latency_ms=ms, error=None, error_kind=None,
                     count=count, fails=0)
        if name in self._source_alerted:
            self._source_alerted.discard(name)
            self._emit(cfg, now, "source_recovered", "info", "数据源已恢复",
                       "%s已恢复正常。" % SOURCE_LABELS[name])

    def _source_fail(self, cfg, now, name, err):
        with self._lock:
            s = self.sources[name]
            s.update(ok=False, error=err.message, error_kind=err.kind, fails=s["fails"] + 1)
            fails = s["fails"]
        log.warning("source %s failed (%s), %d in a row", name, err.kind, fails)
        if fails >= cfg["notify"]["source_error_cycles"] and name not in self._source_alerted:
            self._source_alerted.add(name)
            self._emit(cfg, now, "source_error", "error", "数据源出错",
                       "%s已连续 %d 轮获取失败：%s" % (SOURCE_LABELS[name], fails, err.message))

    def _sources_view(self, cfg, now):
        intervals = {"jobs_active": cfg["poll_seconds"], "jobs_recent": cfg["poll_seconds"],
                     "cci": cfg["cci_poll_seconds"], "afs": cfg["afs_poll_seconds"]}
        out = {}
        with self._lock:
            for name, s in self.sources.items():
                v = dict(s)
                if "backfill" in v:
                    v["backfill"] = dict(v["backfill"])
                upd = v["updated_at"]
                v["stale"] = bool(v["enabled"] and (v["ok"] is False or (
                    upd is not None and now - upd > 3 * intervals[name] + 30)))
                out[name] = v
        out["jobs_recent"]["coverage_from"] = self._coverage_from(cfg, now)
        return out

    def _coverage_from(self, cfg, now):
        """Start of the span with complete job data (older data was never fetched or was pruned)."""
        if not cfg["workspace"]:
            return None
        cov = self.store.kv_get("ws:coverage_from")
        if cov is None:
            return None
        return max(cov, now - cfg["retention_days"] * DAY)

    # ------------------------------------------------------------- events

    def _emit(self, cfg, now, kind, level, title, body, job=None, dedupe=None, notify=True):
        eid = self.store.add_event(now, level, kind, title, body, job, dedupe)
        if eid is None:
            return False
        log.info("event %s", kind)
        n = cfg["notify"]
        allowed = {"job_running": n["job_running"], "job_finished": n["job_finished"],
                   "job_stopped": n["job_finished"], "job_failed": n["job_failed"]}.get(kind, True)
        if notify and allowed and n["enabled"] and self.notifier is not None and not self._stop.is_set():
            self.notifier.send(title, body)
        return True

    def _detect_events(self, cfg, now, jobs, afs):
        me = cfg["user_name"]
        n = cfg["notify"]
        mine = [j for j in jobs if me and j.get("user") == me]
        queue_lim = n["queue_long_minutes"] * 60
        quota = cfg["reserved_quota_gpus"]
        occupied = metrics.reserved_occupied_gpus(jobs, me) if me else 0
        pct = afs.get("used_pct") if afs else None

        if self._baseline and self._observed_at is not None and now - self._observed_at > long_gap(cfg):
            # Nothing was observed for a long time (the computer slept, or the active list
            # kept failing): start a new baseline as after a restart, so jobs that changed
            # state meanwhile are not announced one by one.
            self._reset_baseline()
        self._observed_at = now

        if not self._baseline:
            # First successful round: remember the current state, announce nothing.
            self._baseline = True
            self._baseline_at = now
            for j in mine:
                key = model.job_key(j)
                self._phases[key] = (j["phase"], now)
                if queue_lim and j["phase"] == "queued" and (j.get("wait_s") or 0) >= queue_lim:
                    self._queue_long.add(key)
            if me and quota > 0 and occupied < quota:
                self._idle_since = now
            if pct is not None and pct >= n["afs_warn_pct"] and not self._afs_fired:
                self._set_afs_fired(True)
            return

        for j in mine:
            name, phase = j["name"], j["phase"]
            key = model.job_key(j)
            prev = self._phases.get(key, (None, 0))[0]
            if prev is None:
                created = j.get("created") or 0
                prev = "queued" if created >= self._baseline_at - 60 else phase
            if prev != phase:
                self._on_transition(cfg, now, j, prev, phase)
            self._phases[key] = (phase, now)
            if (queue_lim and phase == "queued" and (j.get("wait_s") or 0) >= queue_lim
                    and key not in self._queue_long):
                self._queue_long.add(key)
                self._emit(cfg, now, "queue_long", "warn", "排队时间过长",
                           "%s 已排队 %d 分钟（%s，%d 卡%s）" % (
                               _job_label(j), _minutes(j.get("wait_s")),
                               j.get("cluster_display") or j.get("cluster"), j.get("gpus") or 0,
                               QUOTA_CN.get(j.get("quota"), "")),
                           job=name, dedupe="queue_long:" + key)

        if me and quota > 0 and occupied < quota:
            if self._idle_since is None:
                self._idle_since = now
            idle_min = (now - self._idle_since) / 60.0
            if not self._idle_fired and idle_min >= n["reserved_idle_minutes"]:
                self._idle_fired = True
                self._emit(cfg, now, "reserved_idle", "warn", "标准卡空着",
                           "已 %d 分钟没有标准资源任务在跑" % int(idle_min))
        else:
            self._idle_since = None
            self._idle_fired = False

        if pct is not None:
            if pct >= n["afs_warn_pct"] and not self._afs_fired:
                self._set_afs_fired(True)
                self._emit(cfg, now, "afs_high", "warn", "AFS 存储快满了",
                           "%s 已用 %s / %s（%.1f%%）" % (afs.get("dir"), afs.get("used_text"),
                                                       afs.get("quota_text"), pct))
            elif pct < n["afs_warn_pct"] - 5 and self._afs_fired:
                self._set_afs_fired(False)

        cutoff = now - 2 * DAY
        for key in [k for k, (_, seen) in self._phases.items() if seen < cutoff]:
            del self._phases[key]

    def _set_afs_fired(self, value):
        self._afs_fired = value
        self.store.kv_set("ws:afs_high_fired", value)

    def _on_transition(self, cfg, now, j, prev, phase):
        name = j["name"]
        key = model.job_key(j)
        label = _job_label(j)
        where = "%s，%d 卡%s" % (j.get("cluster_display") or j.get("cluster"), j.get("gpus") or 0,
                               QUOTA_CN.get(j.get("quota"), ""))
        if phase == "running" and prev in ("queued", "starting"):
            self._emit(cfg, now, "job_running", "info", "任务开始运行",
                       "%s 开始运行（%s），排队 %d 分钟" % (label, where, _minutes(j.get("wait_s"))),
                       job=name, dedupe="job_running:" + key)
        elif phase == "succeeded":
            self._emit(cfg, now, "job_finished", "info", "任务已完成",
                       "%s 运行 %d 分钟后成功结束（%s）" % (label, _minutes(j.get("run_s")), where),
                       job=name, dedupe="job_finished:" + key)
        elif phase == "failed":
            title = "闲时任务结束（可能被回收）" if j.get("maybe_preempted") else "任务失败"
            self._emit(cfg, now, "job_failed", "error", title,
                       "%s 状态变为失败（%s）" % (label, where),
                       job=name, dedupe="job_failed:" + key)
        elif phase in ("stopped", "deleted"):
            self._emit(cfg, now, "job_stopped", "info",
                       "任务已删除" if phase == "deleted" else "任务已停止",
                       "%s 已%s（%s）" % (label, "删除" if phase == "deleted" else "停止", where),
                       job=name, dedupe="job_stopped:" + key)

    # ----------------------------------------------------------- snapshot

    def _gather(self, cfg, now):
        me = cfg["user_name"]
        with self._lock:
            base = list(self._active or []) + list(self._extra_active.values())
            afs_row = self._afs_row
        active, keys = [], set()
        for j in base:
            key = model.job_key(j)
            if key not in keys:
                keys.add(key)
                active.append(model.refresh(dict(j), now, me))
        window = []
        if cfg["workspace"]:
            hours = max(24, cfg["history_hours"])
            for j in self.store.jobs_in_window(now - hours * 3600):
                if model.job_key(j) in keys or model.is_active(j):
                    continue
                window.append(model.refresh(j, now, me))
        afs = None
        if afs_row and cfg["workspace"]:
            afs = metrics.afs_block(afs_row, cfg["afs_volume_id"], config_mod.effective_afs_dir(cfg),
                                    self.store.afs_samples_since(now - 7 * DAY))
        return active, window, active + window, afs

    def _alerts(self, cfg, now, jobs, afs):
        if not cfg["workspace"]:
            return []
        me, n = cfg["user_name"], cfg["notify"]
        out = []
        with self._lock:
            sources = {k: dict(v) for k, v in self.sources.items()}
        for name in SOURCE_NAMES:
            s = sources[name]
            if s["enabled"] and s["ok"] is False:
                out.append({"kind": "source_error",
                            "level": "error" if s["fails"] >= n["source_error_cycles"] else "warn",
                            "title": "%s获取失败" % SOURCE_LABELS[name],
                            "body": s["error"] or "", "source": name})
        lim = n["queue_long_minutes"]
        if me and lim > 0:
            for j in jobs:
                if j.get("user") == me and j.get("phase") == "queued" and (j.get("wait_s") or 0) >= lim * 60:
                    out.append({"kind": "queue_long", "level": "warn", "title": "排队时间过长",
                                "body": "%s 已排队 %d 分钟" % (_job_label(j), _minutes(j["wait_s"])),
                                "job": j["name"]})
        if afs and afs.get("used_pct") is not None and afs["used_pct"] >= n["afs_warn_pct"]:
            out.append({"kind": "afs_high", "level": "warn", "title": "AFS 存储快满了",
                        "body": "已用 %s / %s（%.1f%%）" % (afs.get("used_text"), afs.get("quota_text"),
                                                         afs["used_pct"])})
        if (me and cfg["reserved_quota_gpus"] > 0 and self._idle_since is not None
                and now - self._idle_since >= n["reserved_idle_minutes"] * 60):
            out.append({"kind": "reserved_idle", "level": "warn", "title": "标准卡空着",
                        "body": "已 %d 分钟没有标准资源任务在跑" % int((now - self._idle_since) / 60)})
        out.extend(self.gpu.idle_alerts(cfg))
        return out

    def _assemble(self, cfg, now, active, window, jobs, afs):
        me = cfg["user_name"]
        with self._lock:
            apps = [dict(a, mine=bool(me) and a.get("user") == me) for a in self._cci_apps]
        return {
            "version": 1,
            "generated_at": now,
            "setup_required": not cfg["workspace"],
            "demo": self.demo,
            "config": config_mod.public_config(cfg),
            "sources": self._sources_view(cfg, now),
            "summary": {
                "ws": metrics.summarize_ws(jobs),
                "mine": metrics.summarize_mine(jobs, me, now, cfg["reserved_quota_gpus"]),
                "cci": metrics.cci_summary(apps),
            },
            "clusters": metrics.cluster_rows(jobs, apps, now),
            "jobs": metrics.sort_active(active),
            "recent": metrics.recent_finished(window, now, cfg["history_hours"], RECENT_LIMIT),
            "users": metrics.user_rows(jobs, me, now, cfg["show_other_users"]),
            "cci_apps": apps,
            "afs": afs,
            "node_mix": metrics.node_composition(active, me, self.gpu.models_by_job()),
            "gpu": self.gpu.status(cfg, now),
            "aoss": self.aoss.status(cfg, now),
            "alerts": self._alerts(cfg, now, jobs, afs),
            "events": self.store.recent_events(SNAPSHOT_EVENTS),
            "collector": dict(self.stats),
        }


# ---------------------------------------------------------------- doctor

def doctor_checks(cfg, sco, data_dir=None, aoss=None):
    """Environment self-check; returns [{"name","ok","detail"[,"warn"]}].

    ``aoss`` is the collector's AossScanner; with AOSS turned on, it adds the credentials
    and one one-key listing per bucket (one request each against the monthly budget)."""
    checks = []

    def add(name, ok, detail, warn=False):
        item = {"name": name, "ok": bool(ok), "detail": detail}
        if warn:
            item["warn"] = True
        checks.append(item)

    def add_gpu():
        g = cfg["gpu"]
        if not tty_supported():
            add("显卡采样", False, "%s；节点构成照常显示" % UNSUPPORTED_TTY, warn=True)
        elif not g["enabled"]:
            add("显卡采样", True, "已在设置里关闭；节点构成照常显示")
        else:
            add("显卡采样", True, "每 %d 秒对你自己的在跑节点执行一次只读 exec（nvidia-smi 查询），"
                "每轮最多 %d 个节点、同时 %d 个" % (g["interval_seconds"], g["max_nodes"], g["concurrency"]))

    sco.configure(cfg["sco_path"], cfg["profile"])
    demo = getattr(sco, "is_demo", False)
    exe = None if demo else sco.executable()
    if demo:
        add("找到 sco", True, "演示模式（不调用真实 sco）")
    elif exe:
        add("找到 sco", True, exe)
    else:
        add("找到 sco", False, "没有找到 sco。请先安装并配置商汤大装置命令行工具，或在设置里填写 sco 路径。")
        if not tty_supported():
            add_gpu()  # installing sco would not make sampling work here
        return checks

    try:
        add("sco 版本", True, sco.version() or "未知")
    except ScoError as e:
        add("sco 版本", False, "%s：%s" % (e.kind, e.message))

    ws, me = cfg["workspace"], cfg["user_name"]
    if not ws:
        add("工作空间", False, "还没有设置工作空间名称")
    else:
        try:
            sco.list_jobs(ws, page_size=1, max_pages=1)
            add("工作空间可列任务", True, "可以读取工作空间 %s 的任务列表" % ws)
        except ScoError as e:
            hint = "（请检查 AccessKey 是否配置）" if e.kind == "auth" else ""
            add("工作空间可列任务", False, "%s：%s%s" % (e.kind, e.message, hint))

    mine_raw = []
    if ws and me:
        try:
            mine_raw = [r for r in sco.list_jobs(ws, user_name=me, page_size=20, max_pages=1)
                        if (r.get("ownership") or {}).get("user_name") == me]
            if mine_raw:
                add("能看到我的账号", True, "找到该账号最近的 %d 个任务" % len(mine_raw))
            else:
                add("能看到我的账号", False, "工作空间里还没有该账号的任务（新账号可忽略）", warn=True)
        except ScoError as e:
            add("能看到我的账号", False, "%s：%s" % (e.kind, e.message))
    elif ws:
        add("能看到我的账号", False, "还没有设置账号名", warn=True)

    if ws:
        try:
            apps = sco.list_cci_apps(ws, me)
            add("CCI 应用可读", True, "共 %d 个应用" % len(apps))
        except ScoError as e:
            add("CCI 应用可读", False, "%s：%s" % (e.kind, e.message), warn=True)

    afs_dir = config_mod.effective_afs_dir(cfg)
    vol = cfg["afs_volume_id"] or model.find_afs_volume(mine_raw, me, afs_dir)
    mine_raw = None
    if not vol or not afs_dir:
        add("AFS 可读", False, "未设置 AFS 卷，也没能从任务挂载里识别出来", warn=True)
    else:
        try:
            rows = sco.afs_dir_quota(vol, afs_dir)
            row = next((r for r in rows if r.get("dir") == afs_dir), rows[0] if rows else None)
            if row:
                add("AFS 可读", True, "%s 已用 %s / %s" % (row.get("dir") or afs_dir, row.get("used_text"),
                                                       row.get("quota_text")))
            else:
                add("AFS 可读", False, "没有查到目录配额", warn=True)
        except ScoError as e:
            add("AFS 可读", False, "%s：%s" % (e.kind, e.message), warn=True)

    add_gpu()

    if aoss is not None:
        checks.extend(aoss.doctor_checks(cfg))

    if data_dir:
        ok = os.path.isdir(data_dir) and os.access(data_dir, os.W_OK)
        add("数据目录可写", ok, data_dir if ok else "无法写入 %s" % data_dir)
    return checks
