"""Background collection: polls sco, keeps the store current, builds snapshots, detects events and tells of them."""

import collections
import concurrent.futures as cf
import contextlib
import errno
import logging
import os
import sqlite3
import threading
import time

from . import analytics, insights, metrics, model
from . import aoss as aoss_mod
from . import config as config_mod
from . import gpu as gpu_mod
from . import pool as pool_mod
from . import sco as sco_mod
from .answers import Answers, coverage_from
from .metrics import SOURCE_NAMES, joined
from .notify import Digest, about_run, about_wait, news_of, round_of
from .projects import OTHER, Grouper
from .sco import UNSUPPORTED_TTY, ScoError, explained, is_barred, source_fault, tty_supported

log = logging.getLogger("scpanel.collector")

MAX_DESCRIBE = 40
INCREMENTAL_OVERLAP = 300
RECENT_LIMIT = 300
SNAPSHOT_EVENTS = 50
MESSAGES_KEPT = 200  # for a shell that fetches them (see Collector.messages); it does so every few seconds
PRUNE_EVERY = 3600
USAGE_EVERY = 3600
VOLUME_PROBE_EVERY = 3600
BACKFILL_RETRY = 300
BACKFILL_MAX_PAGES = 100
DAY = 86400.0
# The backfill reaches this far before the 24-hour window, so jobs created earlier that
# ran or ended inside the window are counted too.
BACKFILL_LOOKBACK = DAY
# What the last list of active jobs says about now, in seconds.
LIST_HOLDS = 600
# What SQLite and the system say when something fails, in the words of the page.
_DB_FAULTS = (("full", "磁盘满了"), ("locked", "数据库正被另一个程序占用"), ("readonly", "数据库文件不能写"),
              ("disk i/o", "磁盘读写出错"), ("malformed", "数据库文件坏了"))
_OS_FAULTS = {errno.ENOSPC: "磁盘满了", errno.EDQUOT: "磁盘配额用完了", errno.EIO: "磁盘读写出错",
              errno.EACCES: "没有写文件的权限", errno.EPERM: "没有写文件的权限", errno.EROFS: "磁盘是只读的"}


def _new_source():
    return {"ok": None, "updated_at": None, "latency_ms": None, "error": None, "error_kind": None,
            "count": None, "stale": False, "enabled": True, "fails": 0}


def _timed(fn):
    t0 = time.time()
    value = fn()
    return value, int((time.time() - t0) * 1000)


def fault_text(error):
    """Why something went wrong that is mostly not the platform's fault, for a person."""
    if isinstance(error, ScoError):
        return explained(error.kind, error.message)
    if isinstance(error, OSError) and error.errno in _OS_FAULTS:
        return _OS_FAULTS[error.errno]
    said = str(error).lower() if isinstance(error, sqlite3.Error) else ""
    return next((text for part, text in _DB_FAULTS if part in said), "内部错误：%s" % type(error).__name__)


def _is_stale(cfg, now, name, source):
    """A source is asked again and again. What it said holds for three times that, and a little longer."""
    every = {"cci": cfg["cci_poll_seconds"], "afs": cfg["afs_poll_seconds"]}.get(name, cfg["poll_seconds"])
    asked = source["updated_at"]
    return bool(source["enabled"] and (source["ok"] is False or (asked is not None and now - asked > 3 * every + 30)))


def backfill_span(cfg):
    """Seconds of history the backfill fetches: the snapshot window plus one day."""
    return max(24, cfg["history_hours"]) * 3600 + BACKFILL_LOOKBACK


def refill_from(cfg, now, stopped):
    """Where the list of all jobs has to begin again. ``stopped``: when it ended before a pause, or None.

    A pause can be longer than the usual span, a weekend for example. Going back to where it began
    leaves no day known by half, but what is older than the panel keeps is not worth fetching."""
    since = now - backfill_span(cfg)
    if stopped is None:
        return since
    return min(since, max(stopped - INCREMENTAL_OVERLAP, now - cfg["retention_days"] * DAY))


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
        self._failed = None  # why the last round was not finished
        self._unstored = None  # why something of the last round could not be stored
        self._told = set()  # the ``dedupe`` of events that were told but could not be stored
        # What the notifications say of my runs, and what they would still have to say if the panel were closed now.
        self.digest, self._open, self._asked = Digest(), [], None  # ``_asked``: the round in which it was asked last
        self._telling, self._closed = threading.Lock(), False
        self._messages, self._last_message = collections.deque(maxlen=MESSAGES_KEPT), 0
        self.on_round = lambda: None  # called after every round, finished or not
        self.stats = {"cycles": 0, "cycle_ms": None, "last_cycle_at": None, "described": 0,
                      "deleted": 0, "describe_failed": 0, "vanished_pending": 0, "skipped": 0}
        # Which project a run belongs to, and the statistics for the pages.
        self.answers = Answers(cfg_store, store, clock=clock)
        self._group_lock = threading.Lock()
        # GPU figures of my running nodes, sampled in rounds on a thread of its own so a slow
        # round never holds up the regular collection.
        self.gpu = gpu_mod.GpuSampler(cfg_store, store, sco, clock=clock, emit=self._emit,
                                      on_round=self._new_samples)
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
        self.last_words()
        self.gpu.stop()
        self.aoss.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def wake(self):
        self._wake.set()
        self.aoss.wake()  # only looks again whether a scan is due (settings may have changed)

    def _loop(self):
        while not self._stop.is_set():
            for step in (self.run_cycle, self.on_round):
                try:
                    step()
                except Exception:
                    log.exception("collection cycle failed")
            self._wake.wait(timeout=self.cfg_store.get()["poll_seconds"])
            self._wake.clear()

    @contextlib.contextmanager
    def storing(self):
        """For what is written to the database along the way. A write that fails ends the block and nothing else:
        the numbers of now do not depend on it, and an alert says that something is missing."""
        try:
            yield
        except Exception as e:
            # What SQLite says is enough. Anything else is a mistake of the panel.
            log.warning("cannot store what was collected: %s: %s", type(e).__name__, e,
                        exc_info=not isinstance(e, sqlite3.Error))
            self._unstored = fault_text(e)

    def snapshot(self):
        with self._lock:
            snap = self._snapshot
        cfg, now = self.cfg_store.get(), self.clock()
        if snap is None:
            self.regroup()
            snap = self._assemble(cfg, now, *self._gather(cfg, now))
        return self._aged(cfg, now, snap)

    def _aged(self, cfg, now, snap):
        """``snap``, or when no round is finished any more a copy that is marked as ``stopped``: its sources must not
        go on saying that all is well."""
        failed = self._failed
        late = {name: dict(s, stale=True) for name, s in snap["sources"].items()
                if not s["stale"] and _is_stale(cfg, now, name, s)}
        if snap["setup_required"] or not (failed or late):
            return snap
        alerts = [{"kind": "collect_error", "level": "error", "title": "采集出错",
                   "body": "%s。页面上是之前取到的数。" % failed}] if failed else []
        return dict(snap, stopped=True, sources=dict(snap["sources"], **late), alerts=alerts + snap["alerts"])

    def settings_changed(self):
        """The page saved settings: show what they change at once, and begin a round."""
        cfg = self.cfg_store.get()
        if self._ctx == (cfg["workspace"], cfg["user_name"]):  # else the jobs here are not the ones asked for
            self.regroup()
            self.rebuild_snapshot()
        self.wake()

    def _new_samples(self):
        self.answers.renew()
        self.rebuild_snapshot()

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
            with self._telling:
                self._tell_open()
        # Before anything of the new context is stored; when it fails so does the round.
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
        if (stored_ws, stored_user) != ctx:
            self.store.kv_set("ws:waves_told", None)
            self.store.kv_set("workspace", cfg["workspace"])
            self.store.kv_set("user_name", cfg["user_name"])
        if self._ctx is not None and self._ctx[0] != ctx[0]:
            with self._lock:
                self._reset_state()
        self.answers.renew(Grouper(cfg["projects"]))
        self._reset_baseline()
        with self._telling:
            self.digest, self._asked = Digest(), None
        self._afs_fired = bool(self.store.kv_get("ws:afs_high_fired", False))
        self._ctx = ctx

    def run_cycle(self, backfill="thread"):
        """Run one collection round. ``backfill`` is "thread", "sync" or "skip"."""
        with self._cycle_lock:
            try:
                snap = self._round(backfill)
            except Exception as e:
                self._failed = fault_text(e)
                raise
            self._failed = None
            with self._lock:
                self._snapshot = snap
            return snap

    def _round(self, backfill):
        t0 = time.time()
        now = self.clock()
        self.cfg_store.save_again()  # settings that could not be written so far
        cfg = self.cfg_store.get()
        self.sco.configure(cfg["sco_path"], cfg["profile"])
        self._unstored, self.stats["skipped"] = None, 0
        if cfg["workspace"]:
            self._check_context(cfg)
            self._collect(cfg, now, backfill)
            cfg = self.cfg_store.get()  # the collect step may have filled in the AFS volume
        active, window, jobs, afs = self._gather(cfg, now)
        if cfg["workspace"] and not self._stop.is_set():
            with self.storing():
                self._save_projects()
            if self.sources["jobs_active"]["ok"]:
                with self.storing():
                    self.store.add_history(metrics.history_point(
                        jobs, cfg["user_name"], now, afs["used_bytes"] if afs else None))
                self._detect_events(cfg, now, jobs, afs)
                self.gpu.update_jobs(cfg, active, now)
            try:
                self._tell_news(cfg, now)
            except Exception:  # the numbers themselves are worth more than what is told about them
                log.exception("cannot work out what to tell")
            with self.storing():
                self._save_usage(cfg, now)
            if now - self._last_prune >= PRUNE_EVERY:
                self._last_prune = now
                with self.storing():
                    self.store.prune(now - cfg["retention_days"] * DAY,
                                     detail_cutoff=now - gpu_mod.DETAIL_RETENTION)
        self.stats["cycles"] += 1
        self.stats["cycle_ms"] = int((time.time() - t0) * 1000)
        self.stats["last_cycle_at"] = now
        return self._assemble(cfg, now, active, window, jobs, afs)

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
            return self._normalize(raw, me, now)

        with self.storing():
            self._check_afs_target(cfg["afs_volume_id"], afs_dir)

        watermark = self.store.kv_get("ws:watermark")
        synced_at = self.store.kv_get("ws:synced_at")
        # The other way round it is the clock: it was ahead, and has been set right.
        if (watermark and synced_at and abs(now - synced_at) > long_gap(cfg)
                and synced_at != self._gap_synced_at):
            # The list of new jobs has not been fetched for a long time (the panel was closed,
            # the computer slept, or this list kept failing). Refill history in the background
            # instead of making one round fetch everything created since the old watermark,
            # and continue the incremental list from now. Done once per gap: if the list keeps
            # failing, later rounds keep the new starting point and the backfill state.
            # The event baseline is handled separately (see _detect_events).
            with self.storing():
                if not self.store.kv_get("ws:backfill_from"):
                    self.store.kv_set("ws:backfill_from", synced_at)
                self.store.kv_set("ws:backfill_done", None)
                if synced_at < refill_from(cfg, now, synced_at):
                    self.store.kv_set("ws:coverage_from", None)  # the refill will not reach the gap
                self.store.kv_set("ws:watermark", now - INCREMENTAL_OVERLAP)
                watermark = now - INCREMENTAL_OVERLAP
                self._gap_synced_at = synced_at
                with self._lock:
                    self.sources["jobs_recent"]["backfill"] = {"done": False, "pages": 0, "jobs": 0}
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
                with self.storing():  # what could not be stored is fetched again: the watermark stays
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
                with self._lock:
                    self._active = value
                    self._extra_active = {}
                self._source_ok(cfg, now, "jobs_active", ms, len(value))
                with self.storing():
                    self.store.upsert_jobs(value, seen=now)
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

    def _normalize(self, raw, me, now):
        """The jobs of a list. A record that cannot be read is left out, and counted: it must not cost the others."""
        jobs = []
        for r in raw:
            try:
                jobs.append(model.normalize_job(r, me, now))
            except Exception as e:
                log.warning("left out a job that cannot be read: %s", type(e).__name__)
        with self._lock:
            self.stats["skipped"] += len(raw) - len(jobs)
        return jobs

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
                results[name] = (None, ScoError("server", fault_text(e)), None)
        return results

    def _resolve_vanished(self, cfg, now, active_jobs, recent_jobs):
        """Describe jobs that left the active list to learn their final state."""
        if self._unstored:
            return  # what they say could not be kept either, and every round would ask again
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
            except cf.CancelledError:
                continue
            except Exception as e:  # mostly a ScoError; no other one may cost the rest either
                self.stats["describe_failed"] += 1
                log.info("describe failed (%s)", getattr(e, "kind", type(e).__name__))
                continue
            if not jobs:
                continue
            resolved.extend(jobs)
            self.stats["described"] += 1
            if any(j["phase"] == "deleted" for j in jobs):
                self.stats["deleted"] += 1
        self.stats["describe_failed"] += len(not_done)
        # Jobs still active per describe (e.g. states outside the list filter) count as active.
        with self._lock:
            for job in resolved:
                if model.is_active(job):
                    self._extra_active[model.job_key(job)] = job
        self.store.upsert_jobs(resolved, seen=now)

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
            with self.storing():
                self.store.add_afs_sample(now, row.get("used_bytes"), row.get("quota_bytes"))
        self._next_afs = now + cfg["afs_poll_seconds"]
        self._source_ok(cfg, now, "afs", ms, len(value))

    def _adopt_volume(self, cfg, now, volume_id, fetch_now=False):
        try:
            new_cfg = self.cfg_store.update({"afs_volume_id": volume_id})
        except config_mod.ConfigError:
            return
        self._emit(cfg, now, "afs_detected", "info", "认出了 AFS 卷",
                   "从我的任务的挂载里找到的，开始显示用量", notify=False)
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
        progress = {"done": False, "pages": 0, "jobs": 0}
        try:
            found = self._fetch_history(cfg, now, progress)
        except Exception as e:  # mostly a ScoError, but the database can be full, too
            self._backfill_retry_at = self.clock() + BACKFILL_RETRY
            progress.update(done=False, error=fault_text(e))
            log.warning("backfill failed: %s", getattr(e, "kind", type(e).__name__))
            found = None
        with self._lock:
            self.sources["jobs_recent"]["backfill"] = dict(progress)
        if found and not self.cfg_store.get()["afs_volume_id"]:
            self._adopt_volume(cfg, self.clock(), found)
        if progress["done"] and threading.current_thread() is self._backfill_thread:
            self.wake()

    def _fetch_history(self, cfg, now, progress):
        """List and store what the backfill has to bring, and note down how far back it goes. Returns the id of my
        AFS volume if one of the jobs told it."""
        ws, me = cfg["workspace"], cfg["user_name"]
        afs_dir = config_mod.effective_afs_dir(cfg)
        found = []
        oldest = []
        stopped = self.store.kv_get("ws:backfill_from")
        created_after = refill_from(cfg, now, stopped)

        def on_page(pages, items):
            if self._ctx is None or self._ctx[0] != ws or self._stop.is_set():
                raise ScoError("server", "历史没有取完")
            if not cfg["afs_volume_id"] and not found:
                vid = model.find_afs_volume(items, me, afs_dir)
                if vid:
                    found.append(vid)
            jobs = self._normalize(items, me, now)
            self.store.upsert_jobs(jobs, seen=self.clock())
            created = [j["created"] for j in jobs if j.get("created")]
            if created:
                oldest[:] = [min(created + oldest)]
            progress["pages"] = pages
            progress["jobs"] += len(jobs)
            with self._lock:
                self.sources["jobs_recent"]["backfill"] = dict(progress)

        self.sco.list_jobs(ws, created_after=created_after, on_page=on_page, keep=False, max_pages=BACKFILL_MAX_PAGES)
        if progress["pages"] >= BACKFILL_MAX_PAGES and oldest:
            covered = max(created_after, oldest[0])  # stopped at the page limit
        else:
            prev = self.store.kv_get("ws:coverage_from")
            gap = stopped is not None and stopped < created_after  # what went on in between is not known
            covered = created_after if prev is None or gap else min(prev, created_after)
        self.store.kv_set("ws:coverage_from", covered)
        self.store.kv_set("ws:backfill_from", None)
        self.store.kv_set("ws:backfill_done", {"t": now, "pages": progress["pages"], "jobs": progress["jobs"]})
        progress["done"] = True
        return found[0] if found else None

    # ------------------------------------------------- projects and daily usage

    def regroup(self):
        """Sort my runs into projects, by the rules as they are now, and start the statistics anew.

        Any thread may call this. The last one to do so has read the newest rules."""
        with self._group_lock:
            cfg = self.cfg_store.get()
            me, grouper = cfg["user_name"], Grouper(cfg["projects"], self.store.kv_get("ws:project_slots"))
            grouper.fit(self.answers.runs_since(0, me) if me else (), self.clock())
            self.answers.renew(grouper)
            return grouper

    def with_project(self, job):
        """``job`` with the project it belongs to, None for somebody else's."""
        job["project"] = (self.answers.grouper.of(job.get("display_name") or "", job["name"])
                          if job.get("mine") else None)
        return job

    def _save_projects(self):
        saved = self.regroup().saved()
        if saved != self.store.kv_get("ws:project_slots"):
            self.store.kv_set("ws:project_slots", saved)

    def _save_usage(self, cfg, now):
        """Write the daily usage: today and yesterday once an hour, and more days after a pause.

        At the first start with this table, and when the rules for the projects have changed, these
        are all days that the runs still tell in full. Older days stay as they are."""
        if not cfg["user_name"] or not self.store.kv_get("ws:backfill_done"):
            return  # nobody to do it for, or the runs of a pause are still on their way
        last = self.store.kv_get("ws:usage") or {}
        again = last.get("rules") != cfg["projects"]
        if not again and 0 <= now - last["t"] < USAGE_EVERY:
            return
        days = analytics.covered_days(now, coverage_from(self.store, cfg, now), cfg["retention_days"])
        if not again:
            days = min(days, max(2, analytics.days_from(last["t"], now)))
        if not days:
            return
        since = analytics.day_start(now, 1 - days)
        rows = analytics.usage_days(self.answers.runs_since(since, cfg["user_name"]),
                                    self.store.gpu_samples_since(since), now, days, self.answers.grouper)
        self.store.upsert_usage(analytics.with_known_use(
            rows, self.store.usage_since(rows[0]["day"]), self.store.gpu_history_since(since) if again else ()),
            whole_days=True)
        self.store.kv_set("ws:usage", {"t": now, "rules": cfg["projects"]})
        self.answers.renew()

    # ------------------------------------------------------- source state

    def _source_ok(self, cfg, now, name, ms, count):
        with self._lock:
            s = self.sources[name]
            fails = s["fails"]
            s.update(ok=True, updated_at=now, latency_ms=ms, error=None, error_kind=None,
                     count=count, fails=0)
        if name in self._source_alerted:
            self._source_alerted.discard(name)
            self._emit(cfg, now, "source_recovered", "info", joined("又取到", SOURCE_NAMES[name]) + "了",
                       "之前连续 %d 轮没取到" % fails)

    def _source_fail(self, cfg, now, name, err):
        with self._lock:
            s = self.sources[name]
            s.update(ok=False, error=err.message, error_kind=err.kind, fails=s["fails"] + 1)
            fails = s["fails"]
        log.warning("source %s failed (%s), %d in a row", name, err.kind, fails)
        if fails >= cfg["notify"]["source_error_cycles"] and name not in self._source_alerted:
            self._source_alerted.add(name)
            self._emit(cfg, now, "source_error", "error", joined("取不到", SOURCE_NAMES[name]),
                       "连续 %d 轮没取到。%s" % (fails, source_fault(name, err.kind, err.message)))

    def _sources_view(self, cfg, now):
        out = {}
        with self._lock:
            for name, s in self.sources.items():
                v = dict(s)
                if "backfill" in v:
                    v["backfill"] = dict(v["backfill"])
                v["stale"] = _is_stale(cfg, now, name, v)
                out[name] = v
        out["jobs_recent"]["coverage_from"] = coverage_from(self.store, cfg, now)
        return out

    # ------------------------------------------------------------- events

    def _emit(self, cfg, now, kind, level, title, body, job=None, dedupe=None, notify=True):
        """Note an event down, unless that was done before. ``notify``: tell of it at once, as all do that have a switch
        of their own. Whether anything is new is returned."""
        eid = 0  # what cannot be stored is still told, once
        with self.storing():
            eid = self.store.add_event(now, level, kind, title, body, job, dedupe)
        if eid is None or dedupe in self._told:
            return False
        if dedupe and not eid:
            self._told.add(dedupe)
        log.info("event %s", kind)
        if notify and cfg["notify"]["enabled"] and not self._stop.is_set():
            self.tell(title, body, job)
        return True

    def _emit_run(self, cfg, now, j, kind, level="info"):
        """An event about a run of mine. When it is told, and whether by itself, is up to the digest."""
        n, (title, body) = cfg["notify"], about_run(j, kind)
        switch = {"job_stopped": "job_finished"}.get(kind, "job_reclaimed" if j.get("maybe_preempted") else kind)
        new = self._emit(cfg, now, kind, level, title, body, job=j["name"], dedupe="%s:%s" % (kind, model.job_key(j)),
                         notify=False)
        if new and n["enabled"] and n[switch]:
            with self._telling:
                self.digest.add(news_of(j, now, kind, title, body))

    # ------------------------------------------------------ notifications

    def tell(self, title, body, job=None, asked=False):
        """Note a notification down and show it; returns whether the notifier could. ``job``: the name of the run it is
        about.

        What happens in the demo is made up, so there it is only noted down. This is the one place that decides it,
        whatever shows the notifications. What a person ``asked`` for, the test in the settings, is always shown."""
        shown = asked or not self.demo
        with self._lock:
            self._last_message += 1
            self._messages.append({"id": self._last_message, "t": self.clock(), "title": title, "body": body,
                                   "job": job, "shown": shown})
        return self.notifier.send(title, body) if shown and self.notifier is not None else False

    def messages(self, after=0):
        """The notifications with a higher id than ``after``, and ``open``, what is to be told when the panel is closed
        now. ``shown``: whether it is for the desktop."""
        with self._lock:
            return {"messages": [dict(m) for m in self._messages if m["id"] > after],
                    "open": [{"title": title, "body": body, "job": job, "shown": not self.demo}
                             for title, body, job in self._open]}

    def _tell_news(self, cfg, now):
        """Tell what is due of my runs: one by one, summed up, or only the waves (the setting notify.digest)."""
        n = cfg["notify"]
        with self._telling:
            if self._closed:
                return
            if not n["enabled"]:
                self.digest, self._open = Digest(self.digest.told), []
                return
            if not n["job_reclaimed"]:  # also what was held back before it was switched off
                self.digest.losses = []
            self._asked = v = self._digest_round(cfg, now)
            for title, body, job in self.digest.due(v):
                self.tell(title, body, job)
            some = self.digest.open(v)
            with self._lock:
                self._open = some
            self._save_told()

    def _digest_round(self, cfg, now):
        known, runs = self.sources["jobs_active"]["updated_at"], ()
        try:
            self.digest.learn(self.store.kv_get("ws:waves_told") or ())
            since = self.digest.runs_since(now)
            if since is not None and cfg["notify"]["job_reclaimed"]:
                runs = self.answers.runs_since(since)
        except sqlite3.Error as e:  # then each loss is told by itself
            log.warning("cannot look for waves: %s", e)
        return round_of(now, now if known is None else known, cfg, runs, self.answers.grouper)

    def _save_told(self):
        """Another copy of the panel with the same data, or the next one, must not tell of the same wave."""
        with self.storing():
            if self.digest.told != (self.store.kv_get("ws:waves_told") or []):
                self.store.kv_set("ws:waves_told", self.digest.told)

    def _tell_open(self):
        """Tell at once what the notifications have held back so far; whether there was anything. The caller holds
        ``_telling``."""
        some = self.digest.close(self._asked) if self._asked is not None else []
        with self._lock:
            self._open = []
        for title, body, job in some:
            self.tell(title, body, job)
        if some:
            self._save_told()
        return bool(some)

    def last_words(self):
        """Before the panel is closed: tell what has been held back, and wait until it was handed over. A shell that
        shows the notifications calls this while it still can. Nothing is told after it."""
        if not self._telling.acquire(timeout=3):  # a round that waits for the database
            return
        told = False
        try:
            told = not self._closed and self._tell_open()
        except Exception:
            log.exception("cannot tell what was held back")
        finally:
            self._closed = True
            self._telling.release()
        flush = getattr(self.notifier, "flush", None)
        if told and flush is not None:
            flush()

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
                title, body = about_wait(j, self._usual_wait(key))
                self._emit(cfg, now, "queue_long", "warn", title, body, job=name, dedupe="queue_long:" + key)

        if me and quota > 0 and occupied < quota:
            if self._idle_since is None:
                self._idle_since = now
            idle_min = (now - self._idle_since) / 60.0
            if not self._idle_fired and idle_min >= n["reserved_idle_minutes"]:
                self._idle_fired = True
                self._emit(cfg, now, "reserved_idle", "warn", *self._standard_idle(now))
        else:
            self._idle_since = None
            self._idle_fired = False

        if pct is not None:
            if pct >= n["afs_warn_pct"] and not self._afs_fired:
                self._set_afs_fired(True)
                self._emit(cfg, now, "afs_high", "warn", *self._afs_high(afs))
            elif pct < n["afs_warn_pct"] - 5 and self._afs_fired:
                self._set_afs_fired(False)

        cutoff = now - 2 * DAY
        for key in [k for k, (_, seen) in self._phases.items() if seen < cutoff]:
            del self._phases[key]

    def _set_afs_fired(self, value):
        self._afs_fired = value
        with self.storing():
            self.store.kv_set("ws:afs_high_fired", value)

    def _on_transition(self, cfg, now, j, prev, phase):
        if phase == "running" and prev in ("queued", "starting"):
            self._emit_run(cfg, now, j, "job_running")
        elif phase == "succeeded":
            self._emit_run(cfg, now, j, "job_finished")
        elif phase == "failed":
            self._emit_run(cfg, now, j, "job_failed", "error")
        elif phase in ("stopped", "deleted"):
            self._emit_run(cfg, now, j, "job_stopped")

    def _usual_wait(self, key):
        """What requests like this one wait for, as the page says it, or None."""
        try:
            return next((j["usual"] for j in self.answers.value("forecast")["jobs"] if j["key"] == key), None)
        except Exception:  # the warning itself is worth more
            log.exception("cannot tell what is usual")
            return None

    def _standard_idle(self, now):
        return "标准卡空着", "已经 %s没有任务在用" % analytics.span_text(max(1.0, (now - self._idle_since) / 60.0))

    @staticmethod
    def _afs_high(afs):
        return "AFS 快满了", "已用 %s，%s / %s" % (metrics.pct_text(afs["used_pct"]), afs.get("used_text"),
                                              afs.get("quota_text"))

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
                            "title": joined("取不到", SOURCE_NAMES[name]),
                            "body": source_fault(name, s["error_kind"], s["error"]), "source": name})
        if self._unstored:
            out.append({"kind": "store_error", "level": "error", "title": "记录没存下来",
                        "body": "%s。现在的卡和排队的请求照常更新，历史会缺这一段。" % self._unstored})
        if self.cfg_store.unsaved is not None:
            out.append({"kind": "config_error", "level": "error", "title": "设置没存下来",
                        "body": "%s。现在按新的设置运行，重启面板后会变回原来的。" % fault_text(self.cfg_store.unsaved)})
        lim = n["queue_long_minutes"]
        if me and lim > 0:
            for j in jobs:
                if j.get("user") == me and j.get("phase") == "queued" and (j.get("wait_s") or 0) >= lim * 60:
                    title, body = about_wait(j)
                    out.append({"kind": "queue_long", "level": "warn", "title": title, "body": body, "job": j["name"]})
        if afs and afs.get("used_pct") is not None and afs["used_pct"] >= n["afs_warn_pct"]:
            title, body = self._afs_high(afs)
            out.append({"kind": "afs_high", "level": "warn", "title": title, "body": body})
        if (me and cfg["reserved_quota_gpus"] > 0 and self._idle_since is not None
                and now - self._idle_since >= n["reserved_idle_minutes"] * 60):
            title, body = self._standard_idle(now)
            out.append({"kind": "reserved_idle", "level": "warn", "title": title, "body": body})
        out.extend(self.gpu.idle_alerts(cfg))
        return out

    def _pool_block(self, cfg, now):
        """Who lends nodes to whom among the schedulers on this computer (see pool.py), or None."""
        if not cfg["pool"]["enabled"] or not cfg["workspace"]:
            return None
        if self.demo:
            from .demo import demo_pool
            pool = demo_pool(self.sco.world, now)
        else:
            pool = pool_mod.read_pool(cfg["pool"]["dir"], cfg["workspace"], now)
        if self._ctx is not None:  # the first round has begun, so the jobs that run are those of now
            with self.storing():
                self.store.note_lending(pool, now)
        return pool

    def _assign_projects(self, jobs, pool):
        """Put into every job its project, and the one it works for when it is lent out."""
        for j in jobs:
            self.with_project(j)["serving"] = None
        if pool is None:
            return
        running = [j for j in jobs if j["mine"] and metrics.is_running(j)]
        projects = {p["id"] for p in self.answers.grouper.projects() if p["id"] != OTHER}
        before = self.store.kv_get("ws:pool_lines") or {}
        lines = pool_mod.line_projects(pool, running, projects, before)
        if any(before.get(line) != pid for line, pid in lines.items() if pid):
            with self.storing():
                self.store.kv_set("ws:pool_lines", dict(before, **{line: pid for line, pid in lines.items() if pid}))
        for row in pool["lines"]:
            row["project"] = lines[row["line"]]
        for j in running:
            line = pool["jobs"].get(j["name"], {}).get("serving")
            # A line nobody knows the project of goes by its own name.
            works_for = lines[line] or line if line else None
            j["serving"] = works_for if works_for != j["project"] else None

    def _project_rows(self, cfg, now, jobs, pool):
        of, nodes = {model.job_key(j): j["project"] for j in jobs if j["mine"]}, {}
        for node in self.gpu.fresh_nodes(cfg, now):
            nodes.setdefault(of.get(node["job_key"]), []).append(node)
        return metrics.project_rows(jobs, self.answers.grouper.projects(), now,
                                    {pid: gpu_mod.summarize(some) for pid, some in nodes.items()}, pool is not None)

    def _insights(self, cfg, now, snap):
        """What needs attention now. Without a list of the jobs that is still true, only what is left
        without one: how the sources and the storage do."""
        parts = {"me": cfg["user_name"], "grouper": self.answers.grouper, "sources": snap["sources"],
                 "afs": snap["afs"]}
        listed = snap["sources"]["jobs_active"]["updated_at"]
        if listed is not None and now - listed < LIST_HOLDS:
            parts.update(
                runs=self.answers.runs_since(insights.runs_since(now)), usual=self._usual_wait,
                samples=self.store.gpu_samples_since(analytics.matrix_since(now, insights.CARD_HOURS)),
                older=analytics.LookBack(self.store.gpu_samples_since, now),
                period=cfg["gpu"]["interval_seconds"], mine=snap["summary"]["mine"], cci_apps=snap["cci_apps"],
                coverage_from=snap["sources"]["jobs_recent"]["coverage_from"],
                spot=self.answers.value("spot", hours=insights.SPOT_HOURS))
        try:
            return insights.build(parts, now)
        except Exception:  # the numbers themselves are worth more than a remark about them
            log.exception("cannot work out what needs attention")
            return []

    def _deltas(self, cfg, now, since):
        me = cfg["user_name"]
        return analytics.deltas(self.answers.runs_since(now - 2 * DAY, me) if me else (),
                                self.store.gpu_history_since(now - 2 * analytics.HOUR), now, since if me else None)

    def _sco_line(self, cfg):
        """How the pages have to write a command that a person copies into a terminal, so that it asks the same sco with
        the same profile as the panel: what comes first in the line, "" when no sco was found, and what comes last."""
        exe = None if getattr(self.sco, "is_demo", False) else sco_mod.find_executable(cfg["sco_path"])
        return {"sco_command": aoss_mod.shell_command(exe) if exe else "",
                "sco_flags": " --profile=" + cfg["profile"] if cfg["profile"] else ""}

    def _assemble(self, cfg, now, active, window, jobs, afs):
        me = cfg["user_name"]
        with self._lock:
            apps = [dict(a, mine=bool(me) and a.get("user") == me) for a in self._cci_apps]
        sources, pool = self._sources_view(cfg, now), self._pool_block(cfg, now)
        self._assign_projects(jobs, pool)
        gpu = self.gpu.status(cfg, now)  # first: it picks up what another copy of the panel has sampled
        snap = {
            "version": 1,
            "generated_at": now,
            "setup_required": not cfg["workspace"],
            "stopped": False,  # see _aged
            "demo": self.demo,
            "config": dict(config_mod.public_config(cfg), **self._sco_line(cfg)),
            "sources": sources,
            "summary": {
                "ws": metrics.summarize_ws(jobs),
                "mine": metrics.summarize_mine(jobs, me, now, cfg["reserved_quota_gpus"]),
                "cci": metrics.cci_summary(apps),
            },
            "deltas": self._deltas(cfg, now, sources["jobs_recent"]["coverage_from"]),
            "projects": self._project_rows(cfg, now, jobs, pool),
            "pool": pool,
            "clusters": metrics.cluster_rows(jobs, apps, now),
            "jobs": metrics.sort_active(active),
            "recent": metrics.recent_finished(window, now, cfg["history_hours"], RECENT_LIMIT),
            "users": metrics.user_rows(jobs, me, now, cfg["show_other_users"]),
            "cci_apps": apps,
            "afs": afs,
            "node_mix": metrics.node_composition(active, me, self.gpu.models_by_job()),
            "gpu": gpu,
            "aoss": self.aoss.status(cfg, now),
            "alerts": self._alerts(cfg, now, jobs, afs),
            "events": self.store.recent_events(SNAPSHOT_EVENTS),
            "collector": dict(self.stats),
        }
        snap["insights"] = self._insights(cfg, now, snap) if cfg["workspace"] else []
        return snap


# ---------------------------------------------------------------- doctor

def _signed_in(error):
    """Whether sco is signed in, by how the list of jobs was answered (``error``: a ScoError or None). None when that
    does not tell: who may not see the workspace is refused as well (js/core/status.js has the same rule)."""
    if error is None or error.kind == "not_found":
        return True
    return None if error.kind != "auth" or is_barred(error.kind, error.message) else False


def _platform_checks(cfg, sco, add):
    """What the platform answers. Whether sco is signed in shows in the answer to the list of jobs. When it is not,
    nothing else is asked: every other question would fail for the same reason."""
    ws, me, refused = cfg["workspace"], cfg["user_name"], None

    if not ws:
        add("工作空间", False, "还没有设置工作空间")
    else:
        try:
            sco.list_jobs(ws, page_size=1, max_pages=1)
        except ScoError as e:
            refused = e
        signed_in = _signed_in(refused)
        if signed_in is False:
            return add("sco 已登录", False, refused)
        if signed_in:
            add("sco 已登录", True, "平台认得它的 AccessKey")
        add("工作空间可列任务", not refused, refused or "读得到工作空间 %s 的任务" % ws)

    mine_raw = []
    if ws and me:
        try:
            mine_raw = [r for r in sco.list_jobs(ws, user_name=me, page_size=20, max_pages=1)
                        if (r.get("ownership") or {}).get("user_name") == me]
            if mine_raw:
                add("能看到我的账号", True, "看到了它最近的 %d 个任务" % len(mine_raw))
            else:
                add("能看到我的账号", False, "工作空间里还没有这个账号的任务，新账号不用管", warn=True)
        except ScoError as e:
            add("能看到我的账号", False, e)
    elif ws:
        add("能看到我的账号", False, "还没有设置账号", warn=True)

    if ws:
        try:
            add("CCI 容器可读", True, "共 %d 个容器" % len(sco.list_cci_apps(ws, me)))
        except ScoError as e:
            add("CCI 容器可读", False, e, warn=True)

    afs_dir = config_mod.effective_afs_dir(cfg)
    vol = cfg["afs_volume_id"] or model.find_afs_volume(mine_raw, me, afs_dir)
    if not vol or not afs_dir:
        return add("AFS 可读", False, "没有填 AFS 卷，也没能从任务的挂载里认出来", warn=True)
    try:
        rows = sco.afs_dir_quota(vol, afs_dir)
        row = next((r for r in rows if r.get("dir") == afs_dir), rows[0] if rows else None)
        if row:
            add("AFS 可读", True, "%s 已用 %s / %s" % (row.get("dir") or afs_dir, row.get("used_text"),
                                                   row.get("quota_text")))
        else:
            add("AFS 可读", False, "没有查到目录配额", warn=True)
    except ScoError as e:
        add("AFS 可读", False, e, warn=True, source="afs")


def doctor_checks(cfg, sco, data_dir=None, aoss=None):
    """Environment self-check; returns [{"name","ok","detail"[,"warn"][,"text"]}].

    When a call failed, ``detail`` is the kind of the failure and its message, by which the page knows what to do
    about it, and ``text`` the same for a person.

    ``aoss`` is the collector's AossScanner; with AOSS turned on, it adds the credentials
    and one one-key listing per bucket (one request each against the monthly budget)."""
    checks = []

    def add(name, ok, detail, warn=False, source=None):
        item = {"name": name, "ok": bool(ok), "detail": detail}
        if isinstance(detail, ScoError):
            item.update(detail="%s：%s" % (detail.kind, detail.message),
                        text=source_fault(source, detail.kind, detail.message))
        if warn:
            item["warn"] = True
        checks.append(item)

    def add_gpu():
        g = cfg["gpu"]
        if not tty_supported():
            add("显卡采样", False, "%s。别的页照常" % UNSUPPORTED_TTY, warn=True)
        elif not g["enabled"]:
            add("显卡采样", True, gpu_mod.REASON_TEXT["disabled"] + "，别的页照常")
        else:
            add("显卡采样", True, "每 %s读一轮，只在我自己的任务里运行 nvidia-smi。一轮最多 %d 个任务，同时 %d 个。"
                % (analytics.span_text(g["interval_seconds"] / 60.0), g["max_nodes"], g["concurrency"]))

    sco.configure(cfg["sco_path"], cfg["profile"])
    demo = getattr(sco, "is_demo", False)
    exe = None if demo else sco.executable()
    if demo:
        add("找到 sco", True, "演示模式，不调用真的 sco")
    elif exe:
        add("找到 sco", True, exe)
    else:
        add("找到 sco", False, "没有找到 sco。先装好大装置官方的命令行，装在别处时在设置里填上 sco 的位置")
        if not tty_supported():
            add_gpu()  # installing sco would not make sampling work here
        return checks

    try:
        add("sco 版本", True, sco.version() or "未知")
    except ScoError as e:
        add("sco 版本", False, e)

    _platform_checks(cfg, sco, add)
    add_gpu()

    if aoss is not None:
        checks.extend(aoss.doctor_checks(cfg))

    if data_dir:
        ok = os.path.isdir(data_dir) and os.access(data_dir, os.W_OK)
        add("数据目录可写", ok, data_dir)
    return checks
