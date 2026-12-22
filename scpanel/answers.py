"""The answers of the statistics endpoints: what analytics.py makes of the runs in the database.

This module knows what each of them needs from the database, and keeps an answer for KEEP_S
seconds: the pages of several windows ask for the same thing at the same time. The collector tells
it which project a run belongs to, and when there is something new (:meth:`Answers.renew`).
"""

import json
import threading
import time
from bisect import bisect_right
from collections import OrderedDict

from . import analytics, model
from .metrics import DAY, HOUR
from .projects import Grouper

KEEP_S = 20.0
MAX_KEPT = 64
# Bytes of JSON to keep. All that the pages ask for at the same time is about a quarter of this
# with 10,000 stored runs, where one answer about two weeks has 1.9 MB.
MAX_BYTES = 16 << 20
SPOT_HOURS = 72           # the window that /api/spot shows when none is asked for
LOST_S = 900              # a run that the list of active runs has not had for so long is lost (see Answers._lost)
# The settings that change an answer.
_SETTINGS = ("workspace", "user_name", "show_other_users", "retention_days")


def coverage_from(store, cfg, now):
    """Since when all jobs are known: what was created earlier was never fetched, or is deleted
    again. None while nobody knows."""
    since = store.kv_get("ws:coverage_from") if cfg["workspace"] else None
    return None if since is None else max(since, now - cfg["retention_days"] * DAY)


class _Kept:
    """One answer. The first who asks for it makes it, and the others wait for that."""

    def __init__(self, make, until):
        self.until = until
        self._make, self._lock = make, threading.RLock()
        self._value = self._text = None

    def value(self):
        with self._lock:
            if self._value is None:
                self._value = self._make()
            return self._value

    def text(self):
        """As JSON in UTF-8, which for a large table takes as long as making it. The objects it came
        from are several times as large and are not kept: hardly anybody asks for them after this."""
        with self._lock:
            if self._text is None:
                self._text = json.dumps(self.value(), ensure_ascii=False, separators=(",", ":")).encode(
                    "utf-8", "replace")
                self._value = None
            return self._text

    def size(self):
        return len(self._text or b"")


class Cache:
    """At most MAX_KEPT answers and little more than MAX_BYTES of them, each for KEEP_S seconds."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._kept = OrderedDict()

    def clear(self):
        with self._lock:
            self._kept.clear()

    def get(self, key, make):
        """What is kept for ``key``; ``make()`` makes it when nothing is."""
        with self._lock:
            now = self.clock()
            for k in [k for k, kept in self._kept.items() if kept.until <= now]:
                del self._kept[k]
            if key not in self._kept:
                size = sum(kept.size() for kept in self._kept.values())
                while self._kept and (len(self._kept) >= MAX_KEPT or size > MAX_BYTES):
                    size -= self._kept.popitem(last=False)[1].size()
                self._kept[key] = _Kept(make, now + KEEP_S)
            return self._kept[key]


class Answers:
    """``value(name, ...)`` gives an answer as a dict and ``text(name, ...)`` as JSON; ``name`` is the
    last part of the address, such as "runs", and the arguments are those of the address, checked."""

    def __init__(self, cfg_store, store, clock=time.time, cache=None):
        self.cfg_store = cfg_store
        self.store = store
        self.clock = clock
        self.grouper = Grouper(())
        self._cache = cache or Cache()
        self._lock = threading.Lock()
        self._gone, self._current = {}, False  # what _lost found, and whether that is still up to date

    def renew(self, grouper=None):
        """There are new data, or the projects have changed: forget the answers so far."""
        if grouper is not None:
            self.grouper = grouper
        self._current = False
        self._cache.clear()

    def value(self, name, **args):
        return self._answer(name, args).value()

    def text(self, name, **args):
        return self._answer(name, args).text()

    def _answer(self, name, args):
        cfg, make = self.cfg_store.get(), getattr(self, "_" + name)
        key = (name, tuple(sorted(args.items()))) + tuple(cfg[k] for k in _SETTINGS)
        return self._cache.get(key, lambda: make(cfg, self.clock(), **args))

    def runs_since(self, since, user=None):
        """The runs as Store.runs_since gives them, the active ones among them, but none goes on after it was lost
        (see _lost): its end is when it was seen last. Every figure is made of these."""
        lost, out = self._lost(), []
        for run in self.store.runs_since(since, user):
            if run.key in lost:
                run = analytics.lost_sight(run, lost[run.key])
                if run.ended < since:
                    continue
            elif run.phase == "unknown" and run.ended <= (run.started or run.created or 0):
                # An older panel stored no end for a state it did not know, and so the run was over as it began.
                job, seen = self.store.get_run(run.key) or ({}, None)
                run = run if model.end_known(job) else analytics.lost_sight(run, seen)
            out.append(run)
        return out

    def _lost(self):
        """``{key: seen}`` of the runs that are stored as active and are not: the list of the active ones does not have
        them any more, and the platform did not say what became of them. ``seen`` is when they were there last. As soon
        as it does say, the stored run is another one.

        While the panel looks on it waits LOST_S for that word. What went while the panel was closed or could not read
        the list is lost with the first list without it: else all of it would go on for a while when the panel opens."""
        with self._lock:
            if not self._current:
                self._current, before, seen = True, self._gone, {}
                for key in self.store.active_runs():
                    found = self.store.get_run(key)
                    if found and found[1] is not None:
                        seen[key] = found[1]
                self._gone = {key: t for key, t in seen.items() if before.get(key) == t}
                late = {key: t for key, t in seen.items() if key not in self._gone and t <= self.clock() - LOST_S}
                # There is a point in the history for every round that read the list well.
                rounds = [p["t"] for p in self.store.history_steps(min(late.values()), 60)] if late else []
                for key, t in late.items():
                    without = bisect_right(rounds, t)
                    if without < len(rounds) and max(rounds[without] - t, rounds[-1] - rounds[without]) >= LOST_S:
                        self._gone[key] = t
            return self._gone

    def _mine(self, cfg, since):
        return self.runs_since(since, cfg["user_name"]) if cfg["user_name"] else []

    # ------------------------------------------------------- one for each endpoint

    def _runs(self, cfg, now, hours, scope):
        since = analytics.waves_since(now - hours * HOUR)
        return analytics.runs_answer(self.runs_since(since), self.grouper, now, hours, scope, cfg["user_name"],
                                     cfg["show_other_users"], coverage_from(self.store, cfg, now),
                                     self.store.gpu_use_since)

    def _series(self, cfg, now, hours, by, scope):
        since = now - hours * HOUR
        runs = self.runs_since(since) if scope == "all" else self._mine(cfg, since)
        return analytics.series_answer(runs, self.grouper, now, hours, by, scope, cfg["user_name"])

    def _usage(self, cfg, now, **which):
        """``which``: ``days``, ``month``, or ``first`` and ``last``, see analytics.which_days."""
        span = analytics.span_of(now, **which)
        since = analytics.usage_since(now, span, cfg["retention_days"])
        stored = self.store.usage_since(analytics.usage_first_day(span))
        # While nobody has said who I am, my hours are unknown and not zero.
        known = coverage_from(self.store, cfg, now) if cfg["user_name"] else None
        return analytics.usage_answer(self._mine(cfg, since), stored, self.grouper, now, span, since, known)

    def _spot(self, cfg, now, hours=SPOT_HOURS):
        return self._spot_at(cfg, now, now, hours)

    def _spot_at(self, cfg, now, end, hours):
        """What /api/spot said, or would have said, at ``end``."""
        return analytics.spot_answer(self.runs_since(analytics.spot_since(end, hours)), self.grouper, end, hours,
                                     cfg["user_name"], coverage_from(self.store, cfg, now))

    def _forecast(self, cfg, now):
        return analytics.forecast_answer(self.runs_since(analytics.forecast_runs_since(now)), self.grouper, now,
                                         cfg["user_name"])

    def _matrix(self, cfg, now, hours, ended=False, more=False):
        since = analytics.matrix_since(now, hours)
        return analytics.matrix_answer(self._mine(cfg, since), self.store.gpu_samples_since(since), self.grouper, now,
                                       hours, cfg["user_name"], cfg["gpu"]["interval_seconds"], ended, more,
                                       analytics.LookBack(self.store.gpu_samples_since, now))

    def _report(self, cfg, now, **which):
        """``which``: as for _usage. The clusters and the waves are told from the runs, which do not go back as far
        as the usage."""
        usage = self.value("usage", **which)
        now = usage["now"]  # one moment for all of it: at midnight the days are others
        span = analytics.span_of(now, **which)
        hours = analytics.report_hours(now, span, cfg["retention_days"])
        spot = None if not hours else self.value("spot", hours=hours) if span.end == now else (
            self._spot_at(cfg, now, span.end, hours))
        return analytics.report_answer(usage, spot, span, coverage_from(self.store, cfg, now), bool(cfg["user_name"]))

    # ---------------------------------------------------------------- one run

    def history(self, key):
        """GET /api/job/history: a run by its key, None when it is not known."""
        cfg, now, found = self.cfg_store.get(), self.clock(), self.store.get_run(key)
        me = cfg["user_name"]
        if found is None or not (cfg["show_other_users"] or (me and found[0].get("user") == me)):
            return None
        job, known, others = model.refresh(found[0], now, me), None, ()
        if key in self._lost():
            model.mark_lost(job, found[1])
        end = model.end_time(job) if job["mine"] and job["maybe_preempted"] else None
        if end is not None and cfg["show_other_users"]:  # what others lost at that moment
            known = coverage_from(self.store, cfg, now)
            others = self.store.runs_since(end - analytics.AROUND_S, active=False)
        return analytics.history_answer(job, self.store.gpu_samples_since(0, key), self.store.job_events(job["name"]),
                                        self.runs_since(0, job["user"]), self.grouper, me, now, others, known)
