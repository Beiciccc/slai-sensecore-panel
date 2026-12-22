"""Statistics over runs: the time line, the daily usage, the spot clusters, the forecasts and the report.

Pure functions over ``store.Run`` tuples. They take ``now`` and see the runs as they were at that
moment (what started or ended later has not happened yet), so the same function also tells how
things stood yesterday at this time. A run holds its GPUs from ``started`` up to, but not
including, ``ended``.

A request that has stood in the queue for two hours says that its wait is *longer* than two hours.
Leaving it out makes a cluster where nothing moves look quick, and so does counting two hours as
its wait. The same goes for the life of a job that is still running. Waits and lives are therefore
estimated with Kaplan-Meier (:func:`km`), which uses finished and unfinished observations.
"""

import datetime
import math
import time
from bisect import bisect_left, bisect_right
from collections import Counter, namedtuple
from itertools import accumulate, compress, groupby

from .gpu import IDLE_MEM_PCT, IDLE_STREAK, LOW_UTIL_PCT, SETTLE_S
from .metrics import DAY, HOUR, cluster_kind, percentile, r1, r2
from .model import ACTIVE_PHASES, holds_gpus, job_key
from .projects import OTHER, OTHER_NAME

SURVIVE_S = 300           # a run that lasts this long counts as kept
WAVE_GPUS = 5             # fewer GPUs than this taken back together are not a wave
WAVE_SHARE = .08          # nor is a smaller share of those at work: of a hundred GPUs some go all the time
WAVE_GAP_S = 300
WAVE_JOIN_S = 600         # one that begins this soon after the end of the last one goes on with it,
WAVE_WHOLE_S = 1800       # as long as both together are not longer than this (js/core/waves.js has the same rule)
WAVE_LONG_S = 3 * HOUR    # how far before a window the beginning of its waves is looked for
RECLAIMING_S = 20 * 60    # a cluster counts as reclaiming for this long after the end of a wave
AROUND_S = 300            # what else was taken back so long before or after the end of a run went with it
CRASH_RUNS = 3            # fewer runs that die at once say nothing about their program
CRASH_DAYS = 3            # they are compared with the other runs of these last days
USUAL_CRASH = .1          # the share of runs that die at once, where there is nothing to compare with
CHANCE = .001             # what chance alone brings more often than this is no crash
SAME_SIZE = 20            # with fewer requests for as many GPUs, those for other numbers are asked too
NODE_SIZES = (1, 2, 4, 8)  # the GPUs that one node is asked for with
MIN_WAITS = 3             # fewer observations than this say nothing
FORECAST_HOURS = 72       # what is usual is told from these last hours
LONG_DAYS = 14            # and what is rare from these last days: long lives, waves, the most cards at once
USUAL_WAITS = 10          # with fewer requests of a size in FORECAST_HOURS, those of LONG_DAYS say what is usual
MOOD_HOURS = 3            # the mood of a cluster: these last hours against what is usual
SPEED_PRIOR = 10          # starts as expected that are added to those of the last hours (see _speed)
SUPPLY_AT = (0, 10, 20, 30, 45, 60, 90, 120, 180, 240, 300, 360, 480, 600, 720)
MAX_RUNS = 20000          # rows in one answer
SIBLINGS = 20
CURVE_STEP = .005         # a survival curve leaves out steps smaller than this
MAX_BUCKETS = 288         # columns of the card matrix
MIN_BUCKET_S = 300
FRESH_S = 900             # a sample of a card is current for at least this long (see gpu.MIN_FRESH)
ROUNDS_H = 6              # the hours of samples that tell how often a card has its turn
LOOK_BACK_H = 72          # how long a card is followed back that does not compute
NEAR_S = 900              # a round this far from a moment still speaks for it
MAX_POINTS = 600          # samples of one card in the history of a run
HOUR_DAYS = 31            # days with hourly values
MAX_DAYS = 400            # of a report between two dates

QUOTA_NAMES = {"SPOT": "闲时", "RESERVED": "标准"}
MOOD_TEXT = {"easy": "好抢", "normal": "正常", "hard": "难抢", "reclaiming": "正在回收", "unknown": "说不准"}
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

RUN_FIELDS = ("key", "name", "display_name", "project", "user", "cluster", "quota", "gpus", "mig",
              "created", "started", "ended", "phase", "reclaimed", "util", "samples", "near")
# What stands beside a run of the same name needs neither whose it is nor what everybody's runs and samples say.
SIBLING_FIELDS = tuple(f for f in RUN_FIELDS if f not in ("user", "util", "samples", "near"))
USAGE_SUMS = ("gpu_hours", "spot_hours", "reserved_hours", "runs", "finished", "failed", "never_started", "reclaimed",
              "stopped")
LATER_SUMS = ("never_started", "stopped")  # days that were stored before the panel counted these do not have them


# ---------------------------------------------------------------------------- time


def _sec(t):
    return None if t is None else int(round(t))


def _midnight(day):
    """The first moment of a local calendar day."""
    return datetime.datetime(day.year, day.month, day.day).timestamp()


def day_start(t, days=0):
    """The first moment of the local calendar day that is ``days`` days after the one of ``t``.

    It goes by the calendar: a day on which the clocks change has 23 or 25 hours."""
    return _midnight(datetime.date.fromtimestamp(t) + datetime.timedelta(days))


def days_from(t, now):
    """How many local days there are from the one of ``t`` to today, both counted."""
    return (datetime.date.fromtimestamp(now) - datetime.date.fromtimestamp(t)).days + 1


def day_name(t):
    return datetime.date.fromtimestamp(t).isoformat()


def _day_edges(now, days):
    """The starts of the last ``days`` local days, today the last of them, and the end of today."""
    return [day_start(now, i) for i in range(1 - days, 2)]


def _same_time(day, now):
    """The time of day of ``now`` on another day. It is always a moment of that day: the last hour of a
    day of 25 hours has none of its own there, and the midnight after it belongs to the next day."""
    return min(_midnight(day) + now - day_start(now), _last_moment(day))


def _last_moment(day):
    return _midnight(day + datetime.timedelta(1)) - .001


# The days that something is told of. ``days``: how many, the last of them being the day of ``end``: that is now, or
# their last moment when they are over. ``before`` and ``then`` are the same for the days they are compared with.
# ``month``: which calendar month it is, "2026-11", or None.
Span = namedtuple("Span", "days end before then month")


def span_of(now, days=None, month=None, first=None, last=None):
    """The Span of the last ``days`` days with today, of a calendar ``month`` ("2026-11"), or of the days from ``first``
    to ``last`` ("2026-12-14"), both of them included. ValueError with words for whoever asked when that cannot be.

    Whole days are compared with as many whole days just before them, and a month with the month before, which
    can be longer. What is not over is compared with what those had come to at the same time: else every
    comparison would begin with a loss."""
    today, one = datetime.date.fromtimestamp(now), datetime.timedelta(1)
    if month is not None:
        begin = _date(month + "-01")
        if begin is None:
            raise ValueError("月份要写成 2026-11 这样")
        # One that has not come yet is refused below. The very last one there is has no day after it.
        end = begin if begin > today else (begin + 31 * one).replace(day=1) - one
    elif first is not None or last is not None:
        begin, end = _date(first), _date(last)
        if begin is None or end is None:
            raise ValueError("开始和结束的日期都要写成 2026-12-14 这样")
        if begin > end:
            raise ValueError("开始的日期比结束的晚")
    else:
        begin, end = today - (days - 1) * one, today
    if begin > today:
        raise ValueError("这些天还没到")
    over, end = end < today, min(end, today)
    n, until = (end - begin).days + 1, begin - one  # until: the last of the days before
    if n > MAX_DAYS:
        raise ValueError("最多 %d 天" % MAX_DAYS)
    before = n
    if month is not None:
        before = until.day if over else min(n, until.day)
        until = until.replace(day=before)
    # On the 31st the month before is over, when it had only 30 days.
    then = _last_moment(until) if over or before < n else _same_time(until, now)
    return Span(n, _last_moment(end) if over else now, before, then, month and begin.isoformat()[:7])


def which_days(now, days, month=None, first=None, last=None):
    """The arguments of span_of for somebody who asks for a ``month``, for two dates, or else for the last ``days``
    days: the page and the command line both do. ValueError as span_of, before anything is worked out."""
    which = {"month": month} if month is not None else (
        {"days": days} if first is None and last is None else {"first": first, "last": last})
    span_of(now, **which)
    return which


def _date(text):
    """"2026-12-14" as a date, None when it is none. Of times long ago no computer knows when a day began."""
    try:
        day = datetime.datetime.strptime(text or "", "%Y-%m-%d").date()
    except ValueError:
        return None
    return day if day.year >= 2000 else None


def _hour_start(t):
    """The last full hour of the local clock (not all time zones are whole hours off UTC)."""
    local = time.localtime(t)
    return int(t) - 60 * local.tm_min - local.tm_sec


# ---------------------------------------------------------------- one run at a moment


def reclaimed(run):
    """A spot run that started and then failed. The platform does not say why a run failed, so
    some of these are crashes of the program."""
    return run.phase == "failed" and run.quota == "SPOT" and run.started is not None


def _over(run, now):
    """When the run ended, None if it had not by ``now``.

    A run that is over but has no end, or one before its start, lasted no time at all; it must
    neither count as running for ever nor for less than nothing."""
    end = run.ended
    if end is None and run.phase in ACTIVE_PHASES:
        return None
    first = run.started if run.started is not None else run.created
    if end is None or (first is not None and end < first):
        end = first
    return None if end is None or end > now else end


def lost_sight(run, seen):
    """``run`` as one that was there until ``seen`` and of which nobody knows how it went on: it went no further, in
    any way that can be told. So it neither failed nor was taken back, and it does not go on for ever."""
    times = [t for t in (seen, run.created, run.started) if t is not None]
    return run._replace(ended=max(times) if times else run.ended, phase="unknown")


def _held(run, now):
    """``(start, end)`` of the time the run held its GPUs, ``end`` None while it does.

    None when it has not started."""
    if run.started is None or run.started > now:
        return None
    return run.started, _over(run, now)


def _queued(run, now):
    """``(start, end)`` of the time the request stood in the queue, ``end`` None while it does.

    None when it is not known since when."""
    if run.created is None or run.created > now:
        return None
    if run.started is None:
        return run.created, _over(run, now)
    return run.created, None if run.started > now else max(run.created, run.started)


def _wait(run, now):
    """``(seconds, started)`` of a request with a known ``created``. Not started, because it is
    still in the queue or was given up: the wait would have been longer than that."""
    start, end = _queued(run, now)
    return (now if end is None else end) - start, end is not None and run.started is not None


# ------------------------------------------------------------------------- lookups


def _grouped(grouper):
    """A run of mine -> its project id. Names repeat, so each is looked up once."""
    known = {}

    def project(run):
        label = run.display_name or run.name
        if label not in known:
            known[label] = grouper.of(run.display_name, run.name)
        return known[label]
    return project


def _project_of(grouper, me):
    """The same for everybody's runs: None for those of others."""
    project = _grouped(grouper)
    return lambda run: project(run) if me and run.user == me else None


def _project_list(ids, grouper, names=None):
    """The projects with these ids in the order they are drawn: by colour, then those that only the
    stored days still know, ``other`` last."""
    known = [dict(p) for p in grouper.projects() if p["id"] in ids and p["id"] != OTHER]
    old = sorted(set(ids) - {p["id"] for p in known} - {OTHER})
    known += [{"id": pid, "name": (names or {}).get(pid) or pid, "slot": None, "auto": True} for pid in old]
    if OTHER in ids:
        known.append({"id": OTHER, "name": OTHER_NAME, "slot": None, "auto": True})
    return known


def _cluster_order(names):
    return sorted(names, key=lambda c: (cluster_kind(c) != "computing", c or ""))


def _cluster_names(runs):
    """Cluster -> the name to show."""
    out = {}
    for run in runs:
        if run.cluster_display:
            out[run.cluster] = run.cluster_display
        else:
            out.setdefault(run.cluster, run.cluster or "未知")
    return out


def _by_cluster(runs):
    out = {}
    for run in runs:
        out.setdefault(run.cluster, []).append(run)
    return out


# --------------------------------------------------------------- GPUs in use over time


def step_for(hours):
    """Seconds between the points of a series over ``hours`` hours."""
    for most, step in ((6, 60), (24, 300), (72, 900), (168, 1800)):
        if hours <= most:
            return step
    return 3600


def _grid(t0, t1, step):
    """``t0``, the multiples of ``step`` between them, ``t1``.

    Round moments stay where they are while the window moves on, so a curve does not flicker from
    one refresh to the next. Those within a second of an end are left out: after rounding they
    would be the same moment twice."""
    inner = range(int(math.ceil((t0 + 1) / step)), int(math.floor((t1 - 1) / step)) + 1)
    return ([t0] if t0 < t1 else []) + [float(i * step) for i in inner] + [t1]


def _add_span(diff, t, span, gpus):
    """Count ``gpus`` at every t[i] with start <= t[i] < end, as a step up and a step down."""
    start, end = span
    lo = bisect_left(t, start)
    hi = len(t) if end is None else bisect_left(t, end)
    if lo < hi:
        diff[lo] += gpus
        diff[hi] -= gpus


def series(runs, t0, t1, step, key):
    """GPUs in use by group and GPUs waited for, at moments from ``t0`` to ``t1``.

    ``key(run)`` names the group. The values are exact at each moment, not averages: a run counts
    while started <= t < ended, a request while created <= t < started."""
    t = _grid(t0, t1, step)
    groups, queued = {}, [0] * (len(t) + 1)
    for run in runs:
        if not run.gpus:
            continue
        span = _queued(run, t1)
        if span:
            _add_span(queued, t, span, run.gpus)
        span = _held(run, t1)
        if span:
            k = key(run)
            if k not in groups:
                groups[k] = [0] * (len(t) + 1)
            _add_span(groups[k], t, span, run.gpus)
    return {"t": t, "groups": {k: list(accumulate(d))[:-1] for k, d in groups.items() if any(d)},
            "queued": list(accumulate(queued))[:-1]}


def gpus_at(runs, t):
    """``(GPUs in use, GPUs waited for)`` at one moment."""
    running = queued = 0
    for run in runs:
        held, waited = _held(run, t), _queued(run, t)
        running += run.gpus if held and held[1] is None else 0
        queued += run.gpus if waited and waited[1] is None else 0
    return running, queued


def gpu_hours(runs, t0, t1, key):
    """GPU hours between two moments by ``key(run)``."""
    out = {}
    for run in runs:
        span = _held(run, t1) if run.gpus else None
        if span:
            hours = ((t1 if span[1] is None else span[1]) - max(span[0], t0)) / HOUR * run.gpus
            if hours > 0:
                k = key(run)
                out[k] = out.get(k, 0.0) + hours
    return out


def deltas(mine, trend, now, coverage_from):
    """My figures an hour ago and the GPU hours of the day before the last 24 hours: what stands small
    beside the numbers of now. None where they are not known.

    ``mine``: my runs since then, ``trend``: the points of store.gpu_history_since."""
    def known(seconds):
        return coverage_from is not None and coverage_from <= now - seconds

    running, queued = gpus_at(mine, now - HOUR) if known(HOUR) else (None, None)
    before = gpu_hours(mine, now - 2 * DAY, now - DAY, lambda run: None).get(None, 0.0) if known(2 * DAY) else None
    near = [(abs(p["t"] - (now - HOUR)), p["util"]) for p in trend if p.get("util") is not None]
    far, util = min(near) if near else (NEAR_S, None)
    return {"running_gpus_1h": running, "queued_gpus_1h": queued, "gpu_hours_24h_prev": r2(before),
            "util_1h": util if far < NEAR_S else None}


def _series_heads(by, runs, grouper, groups):
    """``[{"id", "name", "slot"}]`` of the groups in the order they are drawn.

    The slot of a cluster is its place among all clusters of the window and that of a quota is
    fixed: a colour must not pass to another group because one had no GPUs for a while."""
    if by == "project":
        return _project_list(groups, grouper)
    if by == "cluster":
        names = _cluster_names(runs)
        every = [{"id": c, "name": names[c], "slot": i} for i, c in enumerate(_cluster_order(names))]
    else:
        every = [{"id": q, "name": name, "slot": i} for i, (q, name) in enumerate(QUOTA_NAMES.items())]
        every += [{"id": q, "name": "未知", "slot": len(QUOTA_NAMES)} for q in groups if q not in QUOTA_NAMES]
    return [h for h in every if h["id"] in groups]


def series_answer(runs, grouper, now, hours, by, scope, me):
    """GET /api/series. ``runs``: those alive in the window; everybody's when ``scope`` is "all".

    Only my runs have a project, so ``by="project"`` always means mine."""
    if by == "project":
        scope = "mine"
    if scope == "mine":
        runs = [r for r in runs if me and r.user == me]
    key = {"project": _project_of(grouper, me), "cluster": lambda r: r.cluster, "quota": lambda r: r.quota}[by]
    t0 = _sec(now) - hours * 3600  # whole, so that the values are exactly those of the times in the answer
    s = series(runs, t0, now, step_for(hours), key)
    return {"now": _sec(now), "from": t0, "to": _sec(now), "step": step_for(hours),
            "by": by, "scope": scope, "t": [_sec(t) for t in s["t"]],
            "groups": [{"id": h["id"], "name": h["name"], "slot": h["slot"], "values": s["groups"][h["id"]]}
                       for h in _series_heads(by, runs, grouper, s["groups"])],
            "queued": s["queued"]}


# ------------------------------------------------- what clusters take back, and what crashes


def died_at_once(run):
    """The run failed within SURVIVE_S of its start."""
    return run.phase == "failed" and None not in (run.started, run.ended) and run.ended - run.started < SURVIVE_S


class _Traffic:
    """What some runs did by ``now``, to be asked about any moment before it."""

    def __init__(self, runs, now):
        self.lost = {}   # cluster: [(end, run), ...] of what was taken back, in that order
        self.tries = {}  # (cluster, quota): when runs started, and how many of them up to there died at once
        self.steps = {}  # cluster: when its spot runs took GPUs or gave them back, and how many they held from then on
        changes = {}
        for run in sorted((r for r in runs if _held(r, now)), key=lambda r: r.started):
            start, end = _held(run, now)
            times, dead = self.tries.setdefault((run.cluster, run.quota), ([], [0]))
            times.append(start)
            dead.append(dead[-1] + died_at_once(run))
            if run.quota != "SPOT" or not run.gpus:
                continue
            some = changes.setdefault(run.cluster, [])
            some.append((start, run.gpus))
            if end is not None:
                some.append((end, -run.gpus))
                if reclaimed(run):
                    self.lost.setdefault(run.cluster, []).append((end, run))
        for ends in self.lost.values():
            ends.sort(key=lambda e: e[0])
        for cluster, some in changes.items():
            some.sort()
            self.steps[cluster] = [t for t, _ in some], [0] + list(accumulate(gpus for _, gpus in some))

    def held(self, cluster, t):
        """The GPUs that the spot runs of a cluster held at ``t``."""
        times, gpus = self.steps.get(cluster, ((), (0,)))
        return gpus[bisect_right(times, t)]

    def died(self, line, t0, t1):
        """How many runs of a (cluster, quota) started from ``t0`` to ``t1``, and how many of them died at once."""
        times, dead = self.tries.get(line, ((), (0,)))
        i, j = bisect_left(times, t0), bisect_right(times, t1)
        return j - i, dead[j] - dead[i]

    def bursts(self, since, without, min_gpus=WAVE_GPUS, gap=WAVE_GAP_S):
        """``(cluster, [(end, run), ...])`` of the waves that went on at ``since`` or later (see waves), as if the runs
        of ``without``, a _Traffic as well, had never been."""
        gone = {run.key for ends in without.lost.values() for _, run in ends}
        for cluster, ends in self.lost.items():
            ends, first = [e for e in ends if e[1].key not in gone], 0
            for i in range(1, len(ends) + 1):
                if i < len(ends) and ends[i][0] - ends[i - 1][0] < gap:
                    continue
                before = ends[first][0] - 1
                enough = max(min_gpus, WAVE_SHARE * (self.held(cluster, before) - without.held(cluster, before)))
                if ends[i - 1][0] >= since and sum(run.gpus for _, run in ends[first:i]) >= enough:
                    yield cluster, ends[first:i]
                first = i


Crash = namedtuple("Crash", "dead tried usual")  # runs, runs, and the share of the others or None


def at_least(k, n, p):
    """The probability that ``k`` or more of ``n`` happen when each does with probability ``p`` > 0.

    By logarithms: the binomial coefficients of a thousand runs do not fit into a float."""
    if p >= 1:
        return 1.0
    yes, no, every = math.log(p), math.log(1 - p), math.lgamma(n + 1)
    return sum(math.exp(every - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * yes + (n - i) * no)
               for i in range(k, n + 1))


class _Program:
    """The runs of one of my projects, judged at any moment by :meth:`crash`. Those that a wave of the other
    runs explains are left out."""

    def __init__(self, own, every, now, since):
        self.own, self.every = _Traffic(own, now), every
        waves = {}  # cluster: from when to when it took the cards of this project as well, one wave after the other
        for cluster, ends in every.bursts(since, self.own):
            begun, over = waves.setdefault(cluster, ([], []))
            begun.append(ends[0][0] - WAVE_GAP_S)
            over.append(ends[-1][0] + WAVE_GAP_S)

        def explained(run):
            end = _over(run, now) if run.cluster in waves and reclaimed(run) else None
            if end is None:
                return False
            begun, over = waves[run.cluster]
            i = bisect_left(begun, end)
            return i > 0 and end < over[i - 1]
        self.runs = sorted((r for r in own if not explained(r)), key=lambda r: r.started)
        self.starts = [r.started for r in self.runs]

    def crash(self, t):
        """What the runs of the hour before ``t`` say about the program: a Crash, or None."""
        some = self.runs[bisect_left(self.starts, t - HOUR - SURVIVE_S):bisect_right(self.starts, t)]
        # What started a moment ago may still die.
        tried = [r for r in some if t - r.started >= SURVIVE_S or _over(r, t) is not None]
        dead = [r for r in tried if died_at_once(r) and t - HOUR < r.ended <= t]
        if len(dead) < CRASH_RUNS:
            return None
        shares = [(n, self._usual(line, t)) for line, n in Counter((r.cluster, r.quota) for r in tried).items()]
        usual = sum(n * (USUAL_CRASH if share is None else share) for n, share in shares) / len(tried)
        # Never zero: that nobody else had one does not mean that it cannot happen.
        if round(at_least(len(dead), len(tried), max(.01, usual)), 9) > CHANCE:
            return None
        return Crash(dead, tried, None if any(share is None for _, share in shares) else usual)

    def _usual(self, line, t):
        """The share of the other runs of these days that died at once, None with too few to tell."""
        t0, t1 = t - CRASH_DAYS * DAY, t - SURVIVE_S
        (n, dead), (mine, mine_dead) = self.every.died(line, t0, t1), self.own.died(line, t0, t1)
        return (dead - mine_dead) / float(n - mine) if n - mine >= SAME_SIZE else None


def _programs(runs, every, now, since, me, project):
    """``(project id, _Program, when its runs died at once)`` where that happened often enough from ``since`` on.
    ``every``: the _Traffic of ``runs``."""
    own = {}
    for run in runs:
        if me and run.user == me and run.started is not None and run.started <= now:
            own.setdefault(project(run), []).append(run)
    for pid, some in own.items():
        dead = sorted(r.ended for r in some if died_at_once(r) and since - HOUR <= r.ended <= now)
        # As many within an hour as crash() asks for. To look closer takes long, and few projects have them.
        if any(b - a < HOUR for a, b in zip(dead, dead[CRASH_RUNS - 1:])):
            yield pid, _Program(some, every, now, since - 2 * HOUR), dead[bisect_left(dead, since):]


def crashes(runs, now, me, project):
    """``{project id: Crash}`` of my projects whose program crashes now.

    On a busy spot cluster many runs are taken back within five minutes of their start: a few of
    them say nothing. A program crashes when at least CRASH_RUNS of the runs that the project started
    in the last hour died at once, no wave of other runs explains it, and it is too many for chance,
    going by how often the runs of everything else on those clusters do."""
    some = _programs(runs, _Traffic(runs, now), now, now - HOUR, me, project)
    found = {pid: program.crash(now) for pid, program, _ in some}
    return {pid: crash for pid, crash in found.items() if crash}


def _crashed(runs, every, now, since, me, project):
    """My runs that died of their program at or after ``since``, going by what crashes() says now and what it said
    whenever one of them died."""
    found = {}
    for _, program, dead in _programs(runs, every, now, since, me, project):
        for crash in map(program.crash, {now}.union(dead)):
            found.update((r.key, r) for r in (crash.dead if crash else ()) if r.ended >= since)
    return list(found.values())


def waves_since(since):
    """From when on waves() needs everybody's runs: a wave of its window may have begun before it, and what is
    a crash is told by the days before that."""
    return since - WAVE_LONG_S - CRASH_DAYS * DAY


def waves(runs, now, since, min_gpus=WAVE_GPUS, gap=WAVE_GAP_S, me="", project=None):
    """Times when a cluster took many GPUs back at once, oldest first.

    Reclaims of a cluster less than ``gap`` seconds apart belong together. Together they must be at
    least ``min_gpus`` GPUs, and WAVE_SHARE of those that the spot runs there held just before. What
    follows closely on such a wave is no other one (see _joined). A wave that began before ``since``
    and went on after it is there as a whole, if ``runs`` go back so far (see waves_since).

    ``project(run)`` splits my part of them. It also tells the crashes of my own programs apart (see
    crashes), which look like reclaims, but the cluster has nothing to do with them."""
    every, begin = _Traffic(runs, now), since - WAVE_LONG_S
    crashed = _crashed(runs, every, now, begin, me, project) if me and project else ()
    # Joined from well before the window on: where one ends must not depend on where a page begins to look.
    found = sorted((_wave(cluster, ends, me, project)
                    for cluster, ends in every.bursts(begin, _Traffic(crashed, now), min_gpus, gap)),
                   key=lambda w: (w["t"], w["cluster"] or ""))
    return [w for w in _joined(found) if w["t_end"] >= since]


def _wave(cluster, ends, me, project):
    mine = [run for _, run in ends if me and run.user == me]
    by = {}
    for run in mine if project else ():
        pid = project(run)
        by[pid] = by.get(pid, 0) + run.gpus
    return {"cluster": cluster, "t": ends[0][0], "t_end": ends[-1][0],
            "gpus": sum(run.gpus for _, run in ends), "jobs": len(ends),
            "mine_gpus": sum(run.gpus for run in mine), "mine_jobs": len(mine), "projects": by}


def _joined(found):
    """Waves, oldest first, without those that go on with the last one of their cluster: they are added to it.

    A cluster that takes cards back in three bursts within half an hour has done so once for everybody
    who lost some. The times are compared as the answers have them, in whole seconds, or a page that
    joins by the same rule would find something left to join."""
    out, last = [], {}
    for w in found:
        before = last.get(w["cluster"])
        if (before is None or _sec(w["t"]) - _sec(before["t_end"]) >= WAVE_JOIN_S
                or _sec(w["t_end"]) - _sec(before["t"]) > WAVE_WHOLE_S):
            last[w["cluster"]] = w
            out.append(w)
            continue
        before["t_end"] = w["t_end"]
        for k in ("gpus", "jobs", "mine_gpus", "mine_jobs"):
            before[k] += w[k]
        for pid, gpus in w["projects"].items():
            before["projects"][pid] = before["projects"].get(pid, 0) + gpus
    return out


def _wave_rows(found):
    return [dict(w, t=_sec(w["t"]), t_end=_sec(w["t_end"])) for w in found]


# ------------------------------------------------------------- waits and lives (Kaplan-Meier)


def _watch(durations, late=()):
    """``(t, S(t), how many were still watched)`` at the beginning and whenever one of them was last seen (see km)."""
    seen, events, late = {0.0: 0}, {}, sorted(late)
    n = 0
    for seconds, event in durations:
        n += 1
        seen[seconds] = seen.get(seconds, 0) + 1
        if event:
            events[seconds] = events.get(seconds, 0) + 1
    share = 1.0
    for t in sorted(seen):
        there = n - (len(late) - bisect_right(late, t))
        if t in events:
            share *= (there - events[t]) / float(there)
        yield t, share, there
        n -= seen[t]


def km(durations, late=()):
    """The share that lasts longer than t: ``[(t, S(t)), ...]``, a step function from (0, 1) down.

    ``durations``: ``[(seconds, event)]``. ``event`` False means that the end was not seen, only
    that it came later (right censoring). One that was last seen at the moment of an event was
    still there for it. Beyond the longest observation nothing is known: S stays where it is.
    ``late``: for those that were watched only from some age on, that age. They do not count before
    it: had they ended by then, nobody would have seen them (delayed entry)."""
    curve = []
    for t, share, _ in _watch(durations, late):
        if not curve or share < curve[-1][1]:
            curve.append((t, share))
    return curve


def share_at(curve, t):
    """S(t) of a km curve."""
    return curve[max(0, bisect_right(curve, (t, 2.0)) - 1)][1]


def time_of(curve, share):
    """The first t with S(t) <= ``share``; None when the curve stays above it."""
    lo, hi = 0, len(curve)
    while lo < hi:
        mid = (lo + hi) // 2
        if curve[mid][1] <= share + 1e-9:  # 1 - .8 is a little less than .2
            hi = mid
        else:
            lo = mid + 1
    return curve[lo][0] if lo < len(curve) else None


def _lives(runs, now, since, cluster=None):
    """``[(seconds, reclaimed)]`` of the spot runs that started at or after ``since``. One that finished,
    was stopped or is still running was not reclaimed for at least as long as it ran."""
    lives = []
    for run in runs:
        if run.quota != "SPOT" or run.started is None or run.started < since:
            continue
        if cluster_kind(run.cluster) != "computing" if cluster is None else run.cluster != cluster:
            continue
        span = _held(run, now)
        if span:
            start, end = span
            lives.append(((now if end is None else end) - start, end is not None and reclaimed(run)))
    return lives


def _with_tail(curve, every):
    """``curve``, ``[(t, S(t), how many were still watched), ...]``, with the tail of ``every``, the same of more
    days; and the age at which that begins.

    In a few days hardly any run is watched for long, and what a single one does is no record. So this is the
    ``curve`` up to the age T that SAME_SIZE of its runs have reached. From there on what is left goes on falling
    as it does in ``every``: S(t) = S(T) * E(t) / E(T). Both are falling step functions, and so is this. With
    fewer than SAME_SIZE runs there is no such age, and all of it is ``every``."""
    head = [p for p in curve if p[2] >= SAME_SIZE]
    if not head:
        return every, 0
    age, left, _ = head[-1]
    left /= share_at(every, age) or 1
    return head + [(t, share * left, n) for t, share, n in every if t > age], age


def survival(runs, now, since, cluster=None, before=None):
    """How long the spot runs that started at or after ``since`` keep their GPUs.

    The event is the reclaim (see _lives). Without ``cluster``: all computing clusters. ``before``: from when on
    runs tell of the ages that hardly any of the others have reached (see _with_tail); these ages begin at
    ``tail_min``, None where all is told by the runs since ``since``. ``s5`` ... ``s240`` are the shares still there
    after so many minutes, None where no run was watched for that long."""
    lives, tail = _lives(runs, now, since, cluster), None
    curve = list(_watch(lives))
    if before is not None and before < since:
        curve, tail = _with_tail(curve, list(_watch(_lives(runs, now, before, cluster))))
    known, longest = curve[0][2], curve[-1][0]

    def share(minutes):
        s = share_at(curve, minutes * 60)
        return round(s, 4) if known and (minutes * 60 <= longest or s <= 0) else None

    median = time_of(curve, .5)
    return {"n": len(lives), "events": sum(1 for _, event in lives if event),
            "curve": _short_curve(curve) if known else [], "tail_min": None if tail is None else r1(tail / 60),
            "s5": share(5), "s30": share(30), "s60": share(60), "s240": share(240),
            "median_min": None if median is None else r1(median / 60)}


def _kept_for(lives):
    """``kept(seconds)``: how long a run keeps its GPUs on average, of the first ``seconds`` after its start.

    That is the area under the survival curve. Beyond the longest life seen, those that are left
    are taken back at the average rate of all."""
    curve, longest = km(lives), max(seconds for seconds, _ in lives)
    times = [t for t, _ in curve]
    areas = [0.0] + list(accumulate(share * (after - t) for (t, share), after in zip(curve, times[1:])))
    watched = float(sum(seconds for seconds, _ in lives))
    rate = sum(1 for _, event in lives if event) / watched if watched else 0.0

    def kept(seconds):
        t = min(seconds, longest)
        i = bisect_right(times, t) - 1
        beyond = seconds - t
        if rate:
            beyond = (1 - math.exp(-rate * beyond)) / rate
        return areas[i] + curve[i][1] * (t - times[i]) + curve[-1][1] * beyond
    return kept


def first_day(model, lives, day=DAY):
    """The hours that one GPU can be expected to work in the ``day`` seconds after its request, or None.

    ``model``: the waits, ``lives``: see _lives. A request that starts after some time has the rest of the
    day to run in, for as long as it is left alone. This is the average over all the waits there
    are, not what the usual one gives: where half of the requests start at once and the others
    never, a card does not work for a whole day. None with too few of either, and while no run has
    been watched for an hour."""
    if min(model.n, len(lives)) < MIN_WAITS:
        return None
    if max(seconds for seconds, _ in lives) < HOUR and km(lives)[-1][1] > 0:
        return None
    kept, before, total = _kept_for(lives), 1.0, 0.0
    for wait, share in model.curve:
        if wait >= day:
            break
        total += (before - share) * kept(day - wait)
        before = share
    return total / HOUR


def _short_curve(curve):
    """``[[minutes, share, watched]]`` for drawing, up to the end of the longest observation, where the
    knowledge ends. ``watched``: how many runs had come so far, and were there to be seen taken back.

    A point is left out when the share has fallen by less than can be seen, and the number of those watched by
    less than a tenth. That goes on falling where the share stands still: many leave because they finish."""
    out, last, before = [], 0, 0
    for t, share, watched in curve:
        if (out and t < curve[-1][0] and last - share < CURVE_STEP - 1e-9
                and before - watched < max(1, before // 10)):
            continue
        row, last, before = [r1(t / 60), round(share, 4), watched], share, watched
        if out and out[-1][0] == row[0]:
            out[-1] = row
        else:
            out.append(row)
    return out


# What is known about the waits in a queue: the km curve, every wait so far in seconds, sorted, how many, and
# the fewest and the most GPUs that one of these requests was for.
WaitModel = namedtuple("WaitModel", "curve seconds n sizes")


def _line(cluster, quota):
    """The quota whose requests stand in the same line. A debug cluster has a single one."""
    return quota if cluster_kind(cluster) == "computing" else None


def _made(runs, now, since, cluster, quota, gpus=None):
    """The requests made on a cluster at or after ``since``, for just as many GPUs unless ``gpus`` is None.
    ``quota`` None: whatever they asked for.

    They are chosen by the time they were made, never by the time they started: those that
    started lately and those that still wait would be too many long waits."""
    return [r for r in runs if r.cluster == cluster and r.created is not None and since <= r.created <= now
            and (quota is None or r.quota == quota) and (gpus is None or r.gpus == gpus)]


def _requests(runs, now, since, cluster, gpus, quota):
    """The requests made at or after ``since`` that say how long one for ``gpus`` GPUs waits.

    Those for as many GPUs. With fewer than SAME_SIZE of them those for at least half as many: large
    requests wait longer, and nearly all are for a single GPU. All there are when these say nothing
    either."""
    every = _made(runs, now, since, cluster, quota)
    same = [r for r in every if r.gpus == gpus]
    if len(same) >= SAME_SIZE:
        return same
    large = [r for r in every if r.gpus * 2 >= gpus]
    return large if len(large) >= MIN_WAITS else every


def _for_one(runs, now, since, cluster):
    """The requests that say how long one for a single card waits: just those. On a debug cluster there are few of
    them, and none where cards are cut into slices: there the others say it too (see _requests)."""
    quota = _line(cluster, "SPOT")
    return (_requests(runs, now, since, cluster, 1, quota) if quota is None else
            _made(runs, now, since, cluster, quota, 1))


def _wait_model(requests, now):
    waits, sizes = [_wait(r, now) for r in requests], {r.gpus for r in requests}
    return WaitModel(km(waits), sorted(seconds for seconds, _ in waits), len(waits),
                     (min(sizes, default=0), max(sizes, default=0)))


def wait_model(runs, now, since, cluster, gpus, quota="SPOT"):
    """The waits of the requests made on ``cluster`` at or after ``since`` (see eta), of those that are most like
    one for ``gpus`` GPUs (see _requests).

    ``quota`` None: whatever they asked for; spot and standard requests wait for different things."""
    return _wait_model(_requests(runs, now, since, cluster, gpus, quota), now)


def _waits(requests, now):
    """How long these requests waited, in minutes: half of them were started within ``p50``, by the estimate that
    counts those that still wait as such (see km). None where it does not reach so far, and with fewer than
    MIN_WAITS requests. ``started``: how many of the ``n`` wait no longer because they were started. ``max``: the
    longest wait that was seen, that of one which still waits as well."""
    model = _wait_model(requests, now)
    out, known = {"n": model.n, "started": sum(1 for r in requests if _wait(r, now)[1])}, model.n >= MIN_WAITS
    for p in (20, 50, 80, 90):
        t = time_of(model.curve, 1 - p / 100.0) if known else None
        out["p%d" % p] = None if t is None else r1(t / 60)
    return dict(out, max=r1(model.seconds[-1] / 60) if known else None)


def _still_waiting(model, waited_s):
    """The share of the requests that waited longer than ``waited_s`` seconds, None when fewer than
    MIN_WAITS did: a single one is no forecast.

    For a request that is only now being made (0 seconds) nothing is known yet, so all of them
    count, those that started at once as well."""
    if waited_s <= 0:
        return 1.0 if model.n >= MIN_WAITS else None
    if model.n - bisect_right(model.seconds, waited_s) < MIN_WAITS:
        return None
    return share_at(model.curve, waited_s)


def eta(model, waited_s, speed=1.0):
    """When a request that has waited ``waited_s`` seconds will start, in minutes from now.

    ``p50``: half of the requests that had waited this long were started within that time. None
    where the curve does not reach, or when too few requests ever waited this long (see
    _still_waiting). ``n``: the requests this is based on. At ``speed`` .5 a request has at every age
    half the chance of a start that these had (see _speed)."""
    waited_s = max(0.0, waited_s)
    left, out = _still_waiting(model, waited_s), {}
    for name, p in (("p20", .2), ("p50", .5), ("p80", .8)):
        t = None if left is None else time_of(model.curve, left * (1.0 - p) ** (1.0 / speed))
        out[name] = None if t is None else r1((t - waited_s) / 60)
    return dict(out, n=model.n)


def _chance(model, waited_s, minutes, speed=1.0):
    """The probability that such a request starts within ``minutes``; 0 when nothing can be said."""
    left = _still_waiting(model, waited_s)
    return 0.0 if left is None else 1.0 - (share_at(model.curve, waited_s + minutes * 60) / left) ** speed


def wait_by_hour(runs, now, since, cluster):
    """``[[hour, p50 minutes, requests], ...]`` for 0 to 23 h: the wait of a 1-GPU request by the
    local hour in which it was made. p50 is None without requests, or when most of them still wait."""
    return _by_the_hour(_for_one(runs, now, since, cluster), now)


def _by_the_hour(requests, now):
    by = [[] for _ in range(24)]
    for run in requests:
        by[time.localtime(run.created).tm_hour].append(_wait(run, now))
    return [[hour, _half(waits), len(waits)] for hour, waits in enumerate(by)]


def _half(waits):
    """The minutes within which half of the requests were started, by the estimate that counts those that still wait
    as such (see km). None without any, and where it does not reach so far. ``waits``: see _wait."""
    t = time_of(km(waits), .5)
    return None if t is None else r1(t / 60)


def _larger_by_the_hour(runs, now, since, cluster):
    """What wait_by_hour says of one card for the larger of the NODE_SIZES: ``{"2": [...], "4": [...], "8": [...]}``.
    None for a size with fewer requests than the day has hours: they say nothing about any of these."""
    out = {}
    for gpus in NODE_SIZES[1:]:
        some = _made(runs, now, since, cluster, _line(cluster, "SPOT"), gpus)
        out["%d" % gpus] = _by_the_hour(some, now) if len(some) >= 24 else None
    return out


# ----------------------------------------------------------------- the spot clusters


def _counts_for(cluster, run):
    """Whether a run belongs to the traffic of its cluster: spot runs on computing clusters, any
    on the debug ones."""
    return run.started is not None and _line(cluster, "SPOT") in (None, run.quota)


def _survived(run, now):
    """The run lasted SURVIVE_S, or is still running and has done so."""
    start, end = _held(run, now)
    return (now if end is None else end) - start >= SURVIVE_S


def hourly(runs, now, hours, cluster, me=""):
    """``[[t, starts, survived, reclaimed, my_starts, my_reclaimed, p50, asked], ...]``, one row for each
    of the last ``hours`` hours of the clock; the last is the hour under way.

    The first five count GPUs. ``survived`` belongs to the hour of the start, ``reclaimed`` to the hour in which it
    happened. ``asked`` are the requests for one card that were made in the hour, everybody's, and ``p50`` the minutes
    within which half of them were started (see _half), None with fewer than MIN_WAITS."""
    t0 = _hour_start(now) - (hours - 1) * 3600
    rows = [[t0 + i * 3600, 0, 0, 0, 0, 0] for i in range(hours)]
    for run in runs:
        if run.cluster != cluster or not _counts_for(cluster, run) or run.started > now:
            continue
        mine = bool(me) and run.user == me
        if run.started >= t0:
            row = rows[min(int((run.started - t0) // 3600), hours - 1)]
            row[1] += run.gpus
            if _survived(run, now):
                row[2] += run.gpus
            if mine:
                row[4] += run.gpus
        end = _over(run, now)
        if end is not None and end >= t0 and reclaimed(run):
            row = rows[min(int((end - t0) // 3600), hours - 1)]
            row[3] += run.gpus
            if mine:
                row[5] += run.gpus
    waits = [[] for _ in rows]
    for run in _made(runs, now, t0, cluster, _line(cluster, "SPOT"), 1):
        waits[min(int((run.created - t0) // 3600), hours - 1)].append(_wait(run, now))
    return [row + [_half(some) if len(some) >= MIN_WAITS else None, len(some)] for row, some in zip(rows, waits)]


def _lately(runs, now, cluster):
    """The same figures for exactly the last three hours.

    What did not survive is told apart: ``short`` was over within SURVIVE_S, ``fresh`` still runs and
    is younger than that, which is no bad sign at all."""
    since = now - 3 * HOUR
    out = {"starts": 0, "survived": 0, "short": 0, "fresh": 0, "reclaimed": 0}
    for run in runs:
        if not _counts_for(cluster, run) or run.started > now:
            continue
        if run.started >= since:
            out["starts"] += run.gpus
            ended = _held(run, now)[1] is not None
            out["survived" if _survived(run, now) else "short" if ended else "fresh"] += run.gpus
        end = _over(run, now)
        if end is not None and end >= since and reclaimed(run):
            out["reclaimed"] += run.gpus
    out["kept_per_h"] = r1(out["survived"] / 3.0)
    return out


def _in_line(runs, now):
    """The 1-GPU spot requests that stood in the queue in the last MOOD_HOURS hours: ``[(how long each had waited
    when these hours began, and when it was last seen there, whether it was started)]``."""
    since, out = now - MOOD_HOURS * HOUR, []
    for run in runs:
        if run.gpus != 1 or run.quota != "SPOT" or run.created is None or run.created > now:
            continue
        waited, started = _wait(run, now)
        if waited >= since - run.created:
            out.append((max(0.0, since - run.created), waited, started))
    return out


def _moving(runs, now):
    """How long a 1-GPU spot request waits when the queue goes on as in the last MOOD_HOURS hours:
    ``(requests started in them, median minutes, longest wait seen in minutes)``.

    At every age it has the chance of a start that the requests of that age had in these hours,
    those that still wait among them. By the starts alone a queue looks quick in which a few are
    lucky and fifty do not move. The median is None when it is longer than any wait seen."""
    some = _in_line(runs, now)
    p50 = time_of(km([(waited, started) for _, waited, started in some], [t for t, _, _ in some if t]), .5)
    return (sum(1 for _, _, started in some if started), None if p50 is None else p50 / 60,
            max((waited for _, waited, _ in some), default=0.0) / 60)


def _mood(runs, now, last_wave, lately, usual):
    """How hard it is to get a card of a cluster now, measured by the cluster itself.

    ``lately`` is what _pace says, ``usual`` the WaitModel of the requests for one card of the last
    FORECAST_HOURS. With too few starts to go by, the oldest request that still waits speaks for the queue."""
    if last_wave is not None and now - last_wave < RECLAIMING_S:
        return "reclaiming"
    if usual.n < MIN_WAITS:
        return "unknown"
    (starts, p50, longest), p50_usual, p90_usual = lately, time_of(usual.curve, .5), time_of(usual.curve, .1)
    # Without a median the usual wait is longer than any that was seen in these days.
    least = (usual.seconds[-1] if p50_usual is None else p50_usual) / 60
    if starts >= MIN_WAITS and p50 is not None and p50 <= max(10.0, .6 * least):
        return "easy"
    if p50_usual is None:
        return "unknown"  # and nothing can be told to be longer still
    if starts >= MIN_WAITS:
        # The same goes for the wait of now: it is known to be longer than the longest seen, not how much.
        return "hard" if (longest if p50 is None else p50) >= 1.7 * least else "normal"
    waiting = [now - r.created for r in runs if r.phase == "queued" and r.gpus == 1 and r.quota == "SPOT"
               and r.created is not None]
    if not waiting:
        return "unknown"
    return "hard" if p90_usual is not None and max(waiting) > p90_usual else "normal"


def _peak(runs, now, since):
    """The most GPUs in use at one moment from ``since`` on, and when it was so many for the first time. None when
    none were."""
    change = {}
    for run in runs:
        span = _held(run, now) if run.gpus else None
        if span and (span[1] is None or span[1] > since):
            start = max(span[0], since)
            change[start] = change.get(start, 0) + run.gpus
            if span[1] is not None:
                change[span[1]] = change.get(span[1], 0) - run.gpus
    level, most, first = 0, 0, None
    for t in sorted(change):  # all that happened at one moment is counted before the level is looked at
        level += change[t]
        if level > most:
            most, first = level, t
    return None if first is None else {"gpus": most, "t": _sec(first)}


def _rhythm(found, now, known_from):
    """How often a cluster takes cards back: its waves ``found`` of the last LONG_DAYS days, or since ``known_from``,
    from when on all runs are known. None while they are not.

    ``every_h`` is the length of these days divided by the number of waves, None with too few of them. It is not
    the time between those there were: three in one evening and none for two weeks are not one every hour."""
    if known_from is None:
        return None
    since = max(known_from, now - LONG_DAYS * DAY)
    found = [w for w in found if w["t"] >= since]
    return {"days": r1((now - since) / DAY), "n": len(found),
            "every_h": r1((now - since) / HOUR / len(found)) if len(found) >= MIN_WAITS else None,
            "last": {k: _sec(found[-1][k]) for k in ("t", "t_end", "gpus", "mine_gpus")} if found else None}


def _spot_cluster(name, runs, now, hours, me):
    """What /api/spot says of every kind of cluster."""
    since, lately = now - hours * HOUR, forecast_since(now)
    mine = [r for r in runs if me and r.user == me]

    def running(some):
        return sum(r.gpus for r in some if holds_gpus(r.phase, r.started))

    def queued(some):
        return sum(r.gpus for r in some if r.phase in ACTIVE_PHASES and not holds_gpus(r.phase, r.started))

    return {"name": name, "display_name": _cluster_names(runs)[name], "kind": cluster_kind(name),
            "running_gpus": running(runs), "mine_gpus": running(mine),
            "queued_gpus": queued(runs), "mine_queued_gpus": queued(mine),
            "peak": _peak(runs, now, now - LONG_DAYS * DAY),
            "hourly": hourly(runs, now, hours, name, me), "last_3h": _lately(runs, now, name),
            "wait": _waits(_for_one(runs, now, since, name), now),
            "waits": [dict({"gpus": g}, **_waits(_made(runs, now, lately, name, _line(name, "SPOT"), g), now))
                      for g in NODE_SIZES],
            "wait_by_hour": wait_by_hour(runs, now, since, name),
            "wait_by_hour_of": _larger_by_the_hour(runs, now, since, name)}


def _for_standard(runs, now, cluster):
    """What requests for one standard card waited there, those of the last FORECAST_HOURS: ``{"n", "p50", "p80"}`` as
    in ``waits``, None with fewer than MIN_WAITS. They wait for a quota and not for a card (see _line)."""
    waits = _waits(_made(runs, now, forecast_since(now), cluster, "RESERVED", 1), now)
    return {k: waits[k] for k in ("n", "p50", "p80")} if waits["n"] >= MIN_WAITS else None


def _spot_computing(name, runs, found, now, hours, known_from):
    """What it says of a computing cluster besides. ``found``: the waves there.

    What is usual, and the first day of a new request, go by the last FORECAST_HOURS whatever a page shows: neither
    a mood nor an advice must depend on that."""
    requests = _for_one(runs, now, forecast_since(now), name)
    usual = _wait_model(requests, now)
    lately = _pace(runs, now, usual)[1]
    mood = _mood(runs, now, max((w["t_end"] for w in found), default=None), lately, usual)
    return {"survival": survival(runs, now, now - hours * HOUR, name, now - LONG_DAYS * DAY),
            "mood": mood, "mood_text": MOOD_TEXT[mood],
            "wait_now": {"n": lately[0], "p50": r1(lately[1]), "usual_p50": _waits(requests, now)["p50"]},
            "standard": _for_standard(runs, now, name),
            "rhythm": _rhythm(found, now, known_from),
            "first_day_h": r1(first_day(usual, _lives(runs, now, forecast_since(now), name)))}


def _submit(clusters):
    """The computing cluster where a new request works longest within its first day.

    Also when that one is taking cards back at the moment: a wave is over soon, and counts for little
    in a whole day."""
    best = max(clusters, key=lambda c: c["first_day_h"] or 0, default=None)
    if best is None or not best["first_day_h"]:
        return None
    wait, reason = best["wait_now"]["usual_p50"], "现在提交，24 小时里大约能跑 %s" % span_text(best["first_day_h"] * 60)
    return {"cluster": best["name"],
            "reason": reason if wait is None else "要 1 张的请求一般等 %s。%s" % (span_text(wait), reason)}


def spot_since(now, hours):
    """From when on /api/spot needs everybody's runs: for the waves of its window and of the last LONG_DAYS days."""
    return waves_since(now - max(hours * HOUR, LONG_DAYS * DAY))


def spot_answer(runs, grouper, now, hours, me, known_from=None):
    """GET /api/spot. ``runs``: everybody's since spot_since(now, hours), ``known_from``: since when all are known.

    ``wait`` and ``wait_by_hour`` are about requests for one card, spot ones on computing clusters, made in the
    ``hours``, and ``waits`` about those for as many cards as a node can have, always of the last FORECAST_HOURS.
    ``wait_by_hour_of`` has the hours for the larger ones, and ``standard`` the waits for the standard card.
    ``wait_now`` holds the figures behind the mood: the requests for one card started in the last 3 hours, the
    median wait when the queue goes on as in these hours (None: longer than any seen, see _pace), and the usual
    one, which is that of ``waits``. ``first_day_h`` is what ``submit`` goes by."""
    found = waves(runs, now, now - max(hours * HOUR, LONG_DAYS * DAY), me=me, project=_project_of(grouper, me))
    by, clusters = _by_cluster(r for r in runs if r.cluster), []
    for name in _cluster_order(by):
        c = _spot_cluster(name, by[name], now, hours, me)
        c.update(_spot_computing(name, by[name], [w for w in found if w["cluster"] == name], now, hours, known_from)
                 if c["kind"] == "computing" else {"first_day_h": None})
        clusters.append(c)
    return {"hours": hours, "now": _sec(now), "clusters": clusters,
            "waves": _wave_rows([w for w in found if w["t_end"] >= now - hours * HOUR]),
            "submit": _submit([c for c in clusters if c["kind"] == "computing"])}


# ---------------------------------------------------------------------- the forecast


def forecast_since(now):
    """From when on the requests tell what is to be expected."""
    return now - FORECAST_HOURS * HOUR


def forecast_runs_since(now):
    """From when on /api/forecast needs everybody's runs: a size that is seldom asked for has to be looked up
    further back (see usual_waits)."""
    return now - LONG_DAYS * DAY


def wait_models(runs, now):
    """``model(cluster, gpus, quota)``: the wait_model of such requests over the last FORECAST_HOURS,
    made once for each kind. A request on a debug cluster is compared with all those there, one on
    a computing cluster with those of its own quota."""
    by, known = _by_cluster(runs), {}

    def model(cluster, gpus, quota):
        k = cluster, gpus, _line(cluster, quota)
        if k not in known:
            known[k] = wait_model(by.get(cluster, ()), now, forecast_since(now), *k)
        return known[k]
    return model


def _speed(runs, now, curve):
    """How fast the queue of a cluster has moved in the last MOOD_HOURS hours. 1: as the waits of the last days,
    ``curve``, let expect; .5: only half as many requests were started.

    From one age to another the curve gives a request a chance of a start; what it lets expect is the sum
    over those that stood in the queue, each at the ages it had in these hours. With SPEED_PRIOR starts as
    expected on both sides a handful of requests does not decide."""
    def expected(t):
        return -math.log(max(.001, share_at(curve, t)))
    some = _in_line(runs, now)
    return ((SPEED_PRIOR + sum(1 for _, _, started in some if started))
            / (SPEED_PRIOR + sum(expected(waited) - (expected(t) if t else 0.0) for t, waited, _ in some)))


def _pace(runs, now, usual):
    """The figures of the present for the 1-GPU spot requests of a computing cluster: ``(speed, _moving(...))``, the median
    in it being the one that every page and notice tells as the wait of now. ``usual``: their WaitModel over the last
    FORECAST_HOURS.

    The last hours by themselves (_moving) go up and down with a few starts, and the usual waits at the _speed of
    these hours are slow to follow. Over eight days of real requests the mean of both, taken as a factor, came closer
    to what then happened than either. With hardly any starts only the second one is left, unless somebody has been
    waiting for longer than that already. The speed is set so that the usual waits give just this figure: what is said
    of a cluster, of a request in its queue and of one that is made again goes together."""
    speed, (starts, p50, longest) = _speed(runs, now, usual.curve), _moving(runs, now)
    told = eta(usual, 0, speed)["p50"]
    if starts < MIN_WAITS:
        p50 = None if told is None or told < longest else told
    elif p50 is not None and told is not None:
        p50 = math.sqrt(max(.5, p50) * max(.5, told))
        left = share_at(usual.curve, 60 * p50)
        if left < 1:
            speed = math.log(.5) / math.log(max(.001, left))
    return speed, (starts, p50, longest)


def _paces(runs, now):
    """``pace(cluster, quota)``: ``(speed, median wait of a new request for one card)`` of a spot queue (see _pace),
    worked out once. A standard request waits for a quota, and on a debug cluster there is no spot queue: there it is
    1, and None."""
    by, known = _by_cluster(runs), {}

    def pace(cluster, quota):
        if quota != "SPOT" or cluster_kind(cluster) != "computing":
            return 1.0, None
        if cluster not in known:
            some = by.get(cluster, ())
            speed, lately = _pace(some, now, _wait_model(_for_one(some, now, forecast_since(now), cluster), now))
            known[cluster] = speed, lately[1]
        return known[cluster]
    return pace


def _whatif(runs, now, model, pace, clusters):
    """What a spot request made now has to expect on every cluster, for each of the NODE_SIZES.

    A computing cluster has a row for all of them, told by the requests for just as many cards: ``n`` says how many
    these were, and with fewer than MIN_WAITS there are no figures. On a debug cluster, with its single line, the
    row for one card is told by all requests, and there is another only for a size that many asked for."""
    since, by, out = forecast_since(now), _by_cluster(runs), []
    for c in clusters:
        line = _line(c, "SPOT")
        for gpus in NODE_SIZES:
            same = _made(by[c], now, since, c, line, gpus)
            if line is None and gpus > 1 and len(same) < SAME_SIZE:
                continue
            waits, (speed, one) = model(c, gpus, "SPOT") if line is None else _wait_model(same, now), pace(c, "SPOT")
            row = eta(waits, 0, speed)
            if line is not None and gpus == 1 and row["p50"] is not None:
                row["p50"] = None if one is None else r1(one)  # the curve has steps, and this is what the pages show
                row["p20"] = row["p20"] if one is None else min(row["p20"], row["p50"])
                row["p80"] = None if None in (one, row["p80"]) else max(row["p80"], row["p50"])
            out.append(dict({"cluster": c, "gpus": gpus}, **row))
    return out


def usual_waits(runs, now):
    """``usual(cluster, quota, gpus)``: how long requests for as many cards have waited there, whatever the queue does
    at the moment: ``{"gpus", "n", "p50", "p80", "p90", "days"}`` in minutes, by the estimate of _waits, or None.

    Those of the last three days, or with fewer than USUAL_WAITS of them of LONG_DAYS days. None when there are
    fewer than MIN_WAITS even so."""
    by, known = _by_cluster(runs), {}

    def look_up(cluster, line, gpus):
        for days in (FORECAST_HOURS // 24, LONG_DAYS):
            same = _made(by.get(cluster, ()), now, now - days * DAY, cluster, line, gpus)
            if len(same) >= USUAL_WAITS:
                break
        if len(same) < MIN_WAITS:
            return None
        waits = _waits(same, now)
        return dict({k: waits[k] for k in ("n", "p50", "p80", "p90")}, gpus=gpus, days=days)

    def usual(cluster, quota, gpus):
        k = cluster, _line(cluster, quota), gpus
        if k not in known:
            known[k] = look_up(*k)
        return known[k]
    return usual


def _overtaking(runs, now):
    """``overtaken(run)``: how many of the requests that were made later than this one, and stand in the same line,
    have been started before it: ``{"n", "same"}``, ``same`` being those for at least as many cards. A small one
    finds a gap where a large one does not fit; one that is no smaller has been preferred."""
    started = {}  # (cluster, line): {gpus: when those that were started had been made}
    for run in runs:
        if run.created is not None and run.started is not None and run.started <= now:
            sizes = started.setdefault((run.cluster, _line(run.cluster, run.quota)), {})
            sizes.setdefault(run.gpus, []).append(run.created)
    for sizes in started.values():
        for made in sizes.values():
            made.sort()

    def overtaken(run):
        later = [(gpus, len(made) - bisect_right(made, run.created))
                 for gpus, made in started.get((run.cluster, _line(run.cluster, run.quota)), {}).items()]
        return {"n": sum(n for _, n in later), "same": sum(n for gpus, n in later if gpus >= run.gpus)}
    return overtaken


def forecast_answer(runs, grouper, now, me):
    """GET /api/forecast. ``runs``: everybody's since forecast_runs_since(now).

    The waits of the last FORECAST_HOURS say how long a request takes, and the last hours how fast the queue
    moves now (see _pace). ``usual`` of a request of mine is what it is without that (see usual_waits), and
    ``overtaken`` tells who went before it. ``supply`` counts only what the waits so far support: a request that
    has waited longer than nearly all others adds nothing."""
    model, project = wait_models(runs, now), _project_of(grouper, me)
    pace, usual, overtaken = _paces(runs, now), usual_waits(runs, now), _overtaking(runs, now)
    jobs, supply = [], {}
    for run in runs:
        if not me or run.user != me or run.phase != "queued" or run.created is None:
            continue
        waited = max(0.0, now - run.created)
        m, (speed, _) = model(run.cluster, run.gpus, run.quota), pace(run.cluster, run.quota)
        jobs.append(dict({"key": run.key, "name": run.name, "display_name": run.display_name,
                          "project": project(run), "cluster": run.cluster, "quota": run.quota,
                          "gpus": run.gpus, "waited_min": r1(waited / 60),
                          "usual": usual(run.cluster, run.quota, run.gpus), "overtaken": overtaken(run)},
                         **eta(m, waited, speed)))
        expected = supply.setdefault(run.cluster, [0.0] * len(SUPPLY_AT))
        for i, minutes in enumerate(SUPPLY_AT):
            expected[i] += run.gpus * _chance(m, waited, minutes, speed)
    jobs.sort(key=lambda j: (j["p50"] is None, j["p50"] or 0, -j["waited_min"], j["key"]))
    clusters = _cluster_order({r.cluster for r in runs if r.cluster})
    return {"now": _sec(now), "jobs": jobs,
            "whatif": _whatif(runs, now, model, pace, clusters),
            "supply": [{"cluster": c, "at": list(SUPPLY_AT), "expected": [r1(x) for x in supply[c]]}
                       for c in clusters if c in supply]}


# ------------------------------------------------------------------- runs as a table


def _taken_from_others(runs, now, me, known_from):
    """``near(run)``: how many cards of others its cluster took back within AROUND_S seconds of the moment at which
    it took back this run of mine, None where that is not known.

    ``known_from``: since when everybody's runs are known, None when they are not. A 0 says that nobody else
    was hit, so it needs all of them: the others may still be on their way, and on the first day of the
    records those are missing that had been asked for before it."""
    lost = {}
    for run in runs if known_from is not None else ():
        end = _over(run, now) if run.user != me and run.gpus and reclaimed(run) else None
        if end is not None:
            lost.setdefault(run.cluster, []).append((end, run.gpus))
    for cluster, some in lost.items():
        some.sort()
        lost[cluster] = [t for t, _ in some], [0] + list(accumulate(gpus for _, gpus in some))

    def near(run):
        end = _over(run, now) if known_from is not None and me and run.user == me and reclaimed(run) else None
        if end is None or end - AROUND_S < known_from:
            return None
        times, gpus = lost.get(run.cluster, ((), (0,)))
        n = gpus[bisect_right(times, end + AROUND_S)] - gpus[bisect_left(times, end - AROUND_S)]
        return n if n or known_from + DAY <= end <= now - AROUND_S else None
    return near


def _uses(use, runs, me):
    """``used(run)``: ``(utilisation, readings)`` over the whole of a run of mine, for these runs; ``(None, None)``
    for those of others, which nobody samples. ``use``: store.gpu_use_since, asked once for all of them."""
    begun = [r.started for r in runs if me and r.user == me and r.started is not None]
    # Their clocks and ours differ. The oldest one must not lose a reading that it has in a list with older ones.
    sums = use(min(begun) - HOUR) if use and begun else {}

    def used(run):
        if not me or run.user != me:
            return None, None
        total, n = sums.get(run.key, (0, 0))
        return r1(total / n) if n else None, n
    return used


def _wanted(fields):
    """Which of RUN_FIELDS are among ``fields``, for _row."""
    return [f in fields for f in RUN_FIELDS]


def _row(run, project, wanted, use=(None, None), near=None):
    """Those of RUN_FIELDS that are ``wanted``. All of them are written down here, in the same order, and not looked
    up by name: a list can have 20,000 rows. ``ended`` is what the other figures go by (see _over): never before
    ``started``."""
    return list(compress(
        (run.key, run.name, run.display_name, project, run.user, run.cluster, run.quota, run.gpus, run.mig,
         _sec(run.created), _sec(run.started), _sec(_over(run, math.inf)), run.phase, reclaimed(run),
         use[0], use[1], near), wanted))


def runs_answer(runs, grouper, now, hours, scope, me, show_other_users=True, coverage_from=None, use=None):
    """GET /api/runs. ``runs``: everybody's from waves_since() of the window on, whatever ``scope`` is: a
    wave is counted over all of them. The newest run comes first.

    My runs have ``util``, their utilisation over the whole run and not only in the window, with the number
    of readings it is made of (``use``, see _uses), and those that were taken back ``near`` (``coverage_from``, see
    _taken_from_others). What others lost is not told when they are hidden."""
    since, project = now - hours * HOUR, _project_of(grouper, me)
    mine_only = scope != "all" or not show_other_users
    shown = []
    for run in runs:
        if mine_only and not (me and run.user == me):
            continue
        begin = run.created if run.created is not None else run.started if run.started is not None else run.ended
        end = _over(run, now)
        if begin is not None and begin <= now and (end is None or end > since):
            shown.append((begin, run.key, run))
    shown.sort(key=lambda s: (-s[0], s[1]))
    listed = [run for _, _, run in shown[:MAX_RUNS]]
    fields = RUN_FIELDS if scope == "all" else tuple(f for f in RUN_FIELDS if f != "user")
    used, known = _uses(use, listed, me), coverage_from if show_other_users else None
    near = _taken_from_others(runs, now, me, known)
    wanted = _wanted(fields)
    rows = [_row(run, project(run), wanted, used(run), near(run)) for run in listed]
    ids = {row[fields.index("project")] for row in rows} - {None}
    return {"now": _sec(now), "from": _sec(since), "to": _sec(now), "scope": scope, "fields": list(fields),
            "rows": rows, "waves": _wave_rows(waves(runs, now, since, me=me, project=project)),
            "projects": _project_list(ids, grouper), "truncated": len(shown) > MAX_RUNS}


# ---------------------------------------------------------------------- the cards


def by_card(samples):
    """``[(node, gpu, job key, samples of the card)]``; the samples come ordered by card and time."""
    return [(node, gpu, key, list(some))
            for (node, gpu, key), some in groupby(samples, key=lambda s: (s[1], s[2], s[3]))]


def card_key(node, gpu):
    """What a card is called in an address and in the matrix."""
    return "%s#%d" % (node, gpu)


def _worker(node):
    return node.partition("|")[2]


def _mean(values):
    known = [v for v in values if v is not None]
    return r1(sum(known) / len(known)) if known else None


def _sampling_gap(cards):
    """The usual seconds between two samples of a card, None without any. With many nodes a card
    has its turn only every second or third round.

    It goes by the last ROUNDS_H hours that were sampled, however far back the samples go: what a card
    does now must not depend on that."""
    since = max((some[-1][0] for _, _, _, some in cards if some), default=0) - ROUNDS_H * HOUR
    lately, gaps = [some for _, _, _, some in cards if some and some[-1][0] >= since], []
    for some in lately[:400]:
        times = [s[0] for s in some[-50:] if s[0] >= since]
        gaps += [b - a for a, b in zip(times, times[1:])]
    return percentile(gaps, 50)


def fresh_for(cards, period=0):
    """For how many seconds the last sample of a card says what the card does now: three rounds."""
    return max(FRESH_S, 3 * max(period, _sampling_gap(cards) or 0))


class LookBack:
    """All samples of the last LOOK_BACK_H hours of a card, for one that did not compute in any of those that were
    read for all cards.

    ``read(since, job_key)`` is store.gpu_samples_since. It is asked once for a run, however many cards it has, and
    never for one whose cards compute."""

    def __init__(self, read, now):
        self.read, self.since, self.runs = read, now - LOOK_BACK_H * HOUR, {}

    def __call__(self, some):
        """``some``: the samples of the card so far, at least one."""
        _, node, gpu, key = some[-1][:4]
        if key not in self.runs:
            self.runs[key] = {(node, gpu): every for node, gpu, _, every in by_card(self.read(self.since, key))}
        return self.runs[key].get((node, gpu)) or some


def _low(some, since, fresh):
    """The times of the last samples in a row in which a card did not compute, the newest first, and what came
    before them: "work", or "gap" when it had no sample for longer than ``fresh`` seconds, or None: there are
    no samples before them, or none from ``since`` on."""
    low = []
    for s in reversed(some):
        if s[0] < since:
            break
        if low and low[-1] - s[0] > fresh:
            return low, "gap"
        if s[4] is None or s[4] >= LOW_UTIL_PCT:
            return low, "work"
        low.append(s[0])
    return low, None


Standing = namedtuple("Standing", "state low_since longer")


def standing(some, started, now, fresh, older=None):
    """What a card of a running job does now, going by its samples ``some``, the newest last. The
    page and the notices both go by this, so that they count the same cards.

    ``state``: "ok", it computes; "idle", it does not and next to nothing is loaded; "stall", it does
    not and holds memory; "none", there is no fresh reading. A card has to be low in IDLE_STREAK
    samples in a row, and what a job that has just started does says nothing yet: it is loading.
    ``low_since``: the first of these samples, None for the other two. ``longer``: it was so before, for
    nobody knows how long, because the samples begin there.

    A card is followed back for LOOK_BACK_H hours. Where ``some`` do not go back so far, ``older`` (a
    LookBack) has the others: without it the answer would depend on how much was read."""
    if not some or now - some[-1][0] >= fresh or some[-1][4] is None:
        return Standing("none", None, False)
    mem = some[-1][5]
    if mem is None or now - started < SETTLE_S:
        return Standing("ok", None, False)
    since = now - LOOK_BACK_H * HOUR
    low, before = _low(some, since, fresh)
    if older and before is None and some[0][0] > max(since, started):
        low, before = _low(older(some), since, fresh)
    if len(low) < IDLE_STREAK:
        return Standing("ok", None, False)
    longer = before != "work" and low[-1] - started > fresh
    return Standing("idle" if mem < IDLE_MEM_PCT else "stall", low[-1], longer)


def _fill(out, start, end, value):
    for i in range(max(start, 0), min(end, len(out))):
        out[i] = value


def _buckets(some, t0, step, n, until, stays, columns):
    """``[(average, ...), ...]`` of a card in ``n`` buckets from ``t0``: for each of the ``columns`` of its samples
    the average of those in the bucket.

    Rounds are never exactly a bucket apart, and the bucket under way may still wait for its round.
    A bucket without a sample therefore shows the value before it, unless the card then went without
    one for ``stays`` seconds: a gap in the sampling is None. ``until``: when the run ended, or now."""
    out, before = [(None,) * len(columns)] * n, None
    for i, part in groupby(some, key=lambda s: int((s[0] - t0) // step)):
        part = list(part)
        value = tuple(_mean(s[k] for s in part) for k in columns)
        if before and part[0][0] - before[1] < stays:
            _fill(out, before[0] + 1, i, before[2])
        _fill(out, i, i + 1, value)
        before = i, part[-1][0], value
    if before and until - before[1] < stays:
        _fill(out, before[0] + 1, n, before[2])
    return out


def _without_samples(running, cards):
    """Rows for the cards of running runs that have none: sampling is off, or has not come round to them."""
    seen = {}
    for _, _, key, _ in cards:
        seen[key] = seen.get(key, 0) + 1
    return [("%s|" % run.key, gpu, run.key, []) for run in running for gpu in range(seen.get(run.key, 0), run.gpus)]


def matrix_since(now, hours):
    """Since when matrix_answer wants the samples: its buckets lie on round times, so the first one
    begins somewhat before the window. Never less than what _sampling_gap goes by."""
    return now - 1.01 * max(hours, ROUNDS_H) * HOUR - HOUR


_COURSES = {"util": 4, "mem": 5}                   # what a card did, step by step: the name, the place in a sample
_MORE_COURSES = dict(_COURSES, temps=6, powers=7)  # ``temp`` and ``power`` are the last values


def matrix_answer(runs, samples, grouper, now, hours, me, period=MIN_BUCKET_S, ended=False, more=False, older=None):
    """GET /api/gpu/matrix. ``runs``: mine alive in the window, ``samples``: store.gpu_samples_since
    matrix_since, ``period``: gpu.interval_seconds, ``ended``: also the cards of runs that are over,
    ``more``: also the courses of temperature and power.

    The buckets are at least as long as the time between two samples of a card and lie on round
    times, so that they do not move from one answer to the next. ``temp`` and ``power`` are those of
    the last sample, None once it is old. ``state``, ``low_since`` and ``longer`` are what standing
    says, with ``older`` the same for every ``hours``; the buckets do not tell it, because the one under
    way repeats the last sample. For the same reason ``read_at`` says when that was. A running card that has no samples has a row all the same."""
    cards, project = by_card(samples), _project_of(grouper, me)
    usual, fresh = max(period, _sampling_gap(cards) or 0), fresh_for(cards, period)
    # A second of tolerance: rounds 300.4 s apart are meant to be 300 s apart.
    step = int(math.ceil(max(MIN_BUCKET_S, usual - 1, hours * HOUR / MAX_BUCKETS) / 60.0)) * 60
    n = int(math.ceil(hours * HOUR / step))
    t0 = (int(now // step) + 1 - n) * step
    mine = {}
    for run in runs:
        span = _held(run, now) if me and run.user == me else None
        if span and (span[1] is None or (ended and span[1] > t0)):
            mine[run.key] = run, span
    cards += _without_samples([run for run, span in mine.values() if span[1] is None], cards)
    slots = {p["id"]: p["slot"] for p in grouper.projects()}
    courses, out = _MORE_COURSES if more else _COURSES, []
    for node, gpu, key, some in cards:
        if key not in mine:
            continue
        run, (start, end) = mine[key]
        until, lived = (now, n) if end is None else (end, int(math.ceil((end - t0) / step)))
        values = _buckets(some, t0, step, lived, until, 1.5 * usual, tuple(courses.values()))
        values += [(None,) * len(courses)] * (n - lived)
        last = some[-1] if some and until - some[-1][0] < fresh else (None,) * 8
        now_does = standing(some if end is None else (), start, now, fresh, older)
        slot = slots.get(project(run))
        out.append(((slot is None, slot or 0, start, key, node, gpu), dict({
            "key": card_key(node, gpu), "job": run.name, "uid": run.uid, "display_name": run.display_name,
            "project": project(run), "cluster": run.cluster, "quota": run.quota, "worker": _worker(node),
            "gpu": gpu, "gpus": run.gpus, "started": _sec(start), "ended": _sec(end),
            "temp": last[6], "power": last[7], "read_at": _sec(some[-1][0]) if some else None,
            "state": now_does.state, "low_since": _sec(now_does.low_since), "longer": now_does.longer},
            **{name: list(course) for name, course in zip(courses, zip(*values))})))
    out.sort(key=lambda c: c[0])
    return {"now": _sec(now), "from": t0, "step": step, "n": n, "cards": [c for _, c in out]}


def _points(some):
    """``[[t, util, mem, temp, power]]`` of a card, averaged over neighbours when there are too many."""
    size = -(-len(some) // MAX_POINTS) or 1
    out = []
    for i in range(0, len(some), size):
        part = some[i:i + size]
        out.append([_sec(sum(s[0] for s in part) / len(part))] + [_mean(s[k] for s in part) for k in (4, 5, 6, 7)])
    return out


def history_answer(job, samples, events, runs, grouper, me, now=math.inf, others=(), coverage_from=None):
    """GET /api/job/history. ``job``: the normalized job, ``samples``: those of its key, ``events``: the
    log of the panel, ``runs``: whatever may hold runs with the same display name. ``siblings`` is a
    table like the one of /api/runs.

    ``others``: everybody's runs that ended within AROUND_S of its end, for ``near`` (see _taken_from_others)."""
    mine = bool(me) and job.get("user") == me
    label, created = job.get("display_name") or job["name"], job.get("created")
    # A job name can be used again: the events up to the next run of that name are about this one.
    later = [r.created for r in runs if r.name == job["name"] and None not in (r.created, created)
             and r.created > created]
    until = min(later) if later else float("inf")
    alike = [r for r in runs if (r.display_name or r.name) == label and r.user == job.get("user")]
    alike.sort(key=lambda r: (-(r.created or 0), r.key))
    project, near = _project_of(grouper, me), _taken_from_others(others, now, me, coverage_from)
    of = grouper.of(job.get("display_name") or "", job["name"]) if mine else None
    own, wanted = next((r for r in runs if r.key == job_key(job)), None), _wanted(SIBLING_FIELDS)
    return {"job": dict(job, mine=mine, project=of, near=near(own) if own else None),
            "cards": [{"worker": _worker(node), "gpu": gpu, "points": _points(some)}
                      for node, gpu, _, some in by_card(samples)],
            "events": [e for e in events if e.get("job") == job["name"]
                       and (created is None or created - 60 <= e["t"] < until)],
            "siblings": {"fields": list(SIBLING_FIELDS),
                         "rows": [_row(r, project(r), wanted) for r in alike[:SIBLINGS]]}}


# ----------------------------------------------------------------------- the usage


def _run_util(samples, edges):
    """``{(day, job key): mean utilisation}`` over the samples of all cards of a run."""
    sums, day, lo, hi = {}, -1, 0.0, 0.0
    for s in samples:
        if s[4] is None:
            continue
        if not lo <= s[0] < hi:
            day = bisect_right(edges, s[0]) - 1
            if not 0 <= day < len(edges) - 1:
                continue
            lo, hi = edges[day], edges[day + 1]
        both = sums.setdefault((day, s[3]), [0.0, 0])
        both[0] += s[4]
        both[1] += 1
    return {k: total / n for k, (total, n) in sums.items()}


def _peaks(spans, edges):
    """The most GPUs in use at any moment of each day. ``spans``: ``[(start, end or None, gpus)]``."""
    change = {}
    for start, end, gpus in spans:
        change[start] = change.get(start, 0) + gpus
        if end is not None:
            change[end] = change.get(end, 0) - gpus
    times = sorted(change)
    out, level, k = [], 0, 0
    for i in range(len(edges) - 1):
        while k < len(times) and times[k] <= edges[i]:
            level += change[times[k]]
            k += 1
        peak = level  # what goes on over midnight counts for the new day as well
        while k < len(times) and times[k] < edges[i + 1]:
            level += change[times[k]]
            peak = max(peak, level)
            k += 1
        out.append(peak)
    return out


def _per_day(start, end, edges):
    """``(day, hours)`` for each day that the time from ``start`` to ``end`` touches."""
    day = max(0, bisect_right(edges, start) - 1)
    while day < len(edges) - 1 and edges[day] < end:
        yield day, (min(end, edges[day + 1]) - max(start, edges[day])) / HOUR
        day += 1


def _new_cell():
    """One project on one day, while it is added up. ``known`` and ``busy`` are the GPU hours of the
    runs that have samples, and those hours times the utilisation."""
    return dict(dict.fromkeys(USAGE_SUMS, 0), known=0.0, busy=0.0)


def _add_run(cell, run, edges, util, now):
    """Add a run to the days it touched. ``cell(day)`` is where a day of its project is added up."""
    span = _held(run, now)
    if span:
        start, end = span
        if start >= edges[0]:
            cell(bisect_right(edges, start) - 1)["runs"] += 1
        for day, hours in _per_day(start, now if end is None else end, edges) if run.gpus else ():
            c, hours = cell(day), hours * run.gpus
            c["gpu_hours"] += hours
            if run.quota in ("SPOT", "RESERVED"):
                c["spot_hours" if run.quota == "SPOT" else "reserved_hours"] += hours
            if (day, run.key) in util:
                c["known"] += hours
                c["busy"] += hours * util[day, run.key] / 100.0
    over = _over(run, now)
    if over is not None and over >= edges[0]:
        c, ends = cell(bisect_right(edges, over) - 1), {"succeeded": "finished", "failed": "failed"}
        # What was deleted, or ended in a way nobody knows, counts as stopped, as on the pages.
        c["reclaimed" if reclaimed(run) else ends.get(run.phase, "stopped")] += 1
        if run.phase == "failed" and run.started is None:
            c["never_started"] += 1


def _all_projects(cells):
    """The cells of one day added up. A project without samples counts like the others."""
    total = _new_cell()
    for c in cells:
        for k in USAGE_SUMS:
            total[k] += c[k]
        if c["known"]:
            total["known"] += c["gpu_hours"]
            total["busy"] += c["gpu_hours"] * c["busy"] / c["known"]
    return total


def _usage_row(day, project, name, cell, peak):
    row = {"day": day, "project": project, "name": name, "peak_gpus": peak,
           "util_hours": r2(cell["gpu_hours"] * cell["busy"] / cell["known"]) if cell["known"] else None}
    row.update((k, r2(cell[k]) if k.endswith("hours") else cell[k]) for k in USAGE_SUMS)
    return row


def usage_days(runs, samples, now, days, group):
    """Rows of ``usage_daily`` from my runs for the last ``days`` local days, today so far the last.

    Every day has a row for all of them (project ""), and one for each project with any. A run is
    cut at midnight. ``runs`` counts the starts of a day, ``finished``, ``failed``, ``reclaimed`` and ``stopped`` the
    ends, each of them once, so that everything except ``peak_gpus`` adds up over days. ``never_started`` are those of
    the ``failed`` that ended in the queue: nothing had run that could fail. ``util_hours`` are the GPU
    hours times the utilisation of the runs that were sampled that day: one that was too short for
    a sample counts like the others of its project. ``group`` is the Grouper, ``samples`` are those
    of store.gpu_samples_since."""
    edges, project = _day_edges(now, days), _grouped(group)
    util, cells, spans = _run_util(samples, edges), [{} for _ in range(days)], {}
    for run in runs:
        pid = project(run)

        def cell(day, pid=pid):
            if pid not in cells[day]:
                cells[day][pid] = _new_cell()
            return cells[day][pid]
        _add_run(cell, run, edges, util, now)
        span = _held(run, now) if run.gpus else None
        if span:
            spans.setdefault(pid, []).append(span + (run.gpus,))
    peaks = {pid: _peaks(some, edges) for pid, some in spans.items()}
    total = _peaks([s for some in spans.values() for s in some], edges)
    order = _project_list({pid for day in cells for pid in day}, group)
    out = []
    for i, day in enumerate(cells):
        name = day_name(edges[i])
        out.append(_usage_row(name, "", "", _all_projects(day.values()), total[i]))
        out.extend(_usage_row(name, p["id"], p["name"], day[p["id"]], peaks[p["id"]][i] if p["id"] in peaks else 0)
                   for p in order if p["id"] in day)
    return out


def _busy_share(row):
    """The utilisation in a row of usage, 0 to 1; None when nothing was measured."""
    known = row and row["gpu_hours"] and row["util_hours"] is not None
    return row["util_hours"] / row["gpu_hours"] if known else None


def with_known_use(rows, stored, trend=()):
    """``rows`` of usage_days, to be stored, with a utilisation for those without samples.

    ``stored`` are the rows of these days from the last time: what was measured then still holds when
    its samples are gone. ``trend`` are the points of store.gpu_history_since. Versions before 1.0
    kept only those averages over all my cards, which speak for a day of all projects together."""
    table, days = {(r["day"], r["project"]): r for r in stored}, {}
    for p in trend:
        if p.get("util") is not None and p.get("gpus"):
            both = days.setdefault(day_name(p["t"]), [0.0, 0])
            both[0] += p["util"] / 100.0 * p["gpus"]
            both[1] += p["gpus"]
    out = []
    for r in rows:
        share = _busy_share(r)
        if share is None:
            share = _busy_share(table.get((r["day"], r["project"])))
            if share is None and not r["project"] and r["day"] in days:
                share = days[r["day"]][0] / days[r["day"]][1]
            if share is not None:
                r = dict(r, util_hours=r2(r["gpu_hours"] * share))
        out.append(r)
    return out


def covered_days(now, coverage_from, retention_days):
    """How many of the last local days, today so far among them, the stored runs tell in full.

    Only those may go from usage_days to usage_daily: the row of a day that is known in part would
    stay there as a bad day. 0 without coverage, and until the first midnight after it began."""
    if coverage_from is None:
        return 0
    since, days = max(coverage_from, now - retention_days * DAY), 0
    while day_start(now, -days) >= since:
        days += 1
    return days


def usage_since(now, span, retention_days):
    """The local midnight from which on /api/usage needs my runs: that of the day the last one is compared
    with, but at most HOUR_DAYS back and no day whose runs may have been pruned."""
    return max(day_start(span.then), day_start(span.end, -HOUR_DAYS), _next_midnight(now - retention_days * DAY))


def _next_midnight(t):
    """The first local midnight at or after ``t``."""
    return day_start(t - .001, 1)


def usage_first_day(span):
    """The first of the days that those of ``span`` are compared with (store.usage_since)."""
    return day_name(day_start(span.then, 1 - span.before))


def _sum_usage(rows):
    """Usage of several days as one: sums, and the highest peak. All None without a day.

    ``util_hours`` covers the days that have samples, and ``util_pct`` is their utilisation: it must
    not be worked out from the GPU hours of days on which nothing was measured. Whoever prints it
    rounds it. If it came rounded, 72.46 would be 73 in the end."""
    if not rows:
        return dict.fromkeys(USAGE_SUMS + ("util_hours", "util_pct", "peak_gpus"))
    out = {k: sum(r[k] or 0 for r in rows) for k in USAGE_SUMS}
    out.update((k, r2(out[k])) for k in USAGE_SUMS if k.endswith("hours"))
    out.update((k, None) for k in LATER_SUMS if any(r[k] is None for r in rows))
    out["peak_gpus"] = max(r["peak_gpus"] or 0 for r in rows)
    measured = [r for r in rows if r["util_hours"] is not None and r["gpu_hours"]]
    out["util_hours"] = r2(sum(r["util_hours"] for r in measured)) if measured else None
    out["util_pct"] = (round(100.0 * out["util_hours"] / sum(r["gpu_hours"] for r in measured), 3)
                       if measured else None)
    return out


def _period(days, names):
    """The totals of the days in ``names`` with the GPU hours by project; ``days``: ``{day: {project: row}}``."""
    rows = [days[n] for n in names if n in days]
    out = _sum_usage([r[""] for r in rows])
    by = {}
    for r in rows:
        for pid, row in r.items():
            if pid:
                by[pid] = by.get(pid, 0) + (row["gpu_hours"] or 0)
    return dict(out, by_project={pid: r2(h) for pid, h in by.items()})


def _usage_table(rows):
    """``{day: {project: row}}`` of the days that have a row for all projects."""
    out = {}
    for r in rows:
        out.setdefault(r["day"], {})[r["project"]] = dict(dict.fromkeys(LATER_SUMS), **r)
    return {day: some for day, some in out.items() if "" in some}


def _measured_again(fresh, stored):
    """Fresh rows with the utilisation of the stored ones: it was worked out from the samples of the
    day, which need not be read for every answer. All projects together have what each of them has:
    the hours went on since the rows were stored, for some projects more than for others."""
    for day, rows in fresh.items():
        for pid, row in rows.items():
            share = _busy_share(stored.get(day, {}).get(pid))
            if share is not None:
                row["util_hours"] = r2(row["gpu_hours"] * share)
        measured = [r for pid, r in rows.items() if pid and r["util_hours"] is not None and r["gpu_hours"]]
        if measured:
            share = sum(r["util_hours"] for r in measured) / sum(r["gpu_hours"] for r in measured)
            rows[""]["util_hours"] = r2(rows[""]["gpu_hours"] * share)
    return fresh


def _part_of_day(rows, share):
    """A stored day up to the time of day at which ``share`` of it is over, as if it had been even."""
    out = {}
    for pid, r in rows.items():
        out[pid] = dict(r)
        for k in USAGE_SUMS + ("util_hours",):
            if r[k] is not None:
                out[pid][k] = r2(r[k] * share) if k.endswith("hours") else int(round(r[k] * share))
    return out


def _hour_values(runs, now, t0, key):
    """``{key: GPU hours in each hour from t0 to now}``."""
    n = int(math.ceil((now - t0) / HOUR))
    whole, part = {}, {}  # GPUs at work for the whole hour as steps up and down; pieces of hours
    for run in runs:
        span = _held(run, now) if run.gpus else None
        if not span or (span[1] is not None and span[1] <= t0):
            continue
        a, b = max(0.0, span[0] - t0) / HOUR, ((now if span[1] is None else span[1]) - t0) / HOUR
        k, i, j = key(run), int(a), int(b)
        if k not in part:
            whole[k], part[k] = [0] * (n + 2), [0.0] * (n + 1)
        if i == j:
            part[k][i] += (b - a) * run.gpus
            continue
        part[k][i] += (i + 1 - a) * run.gpus
        part[k][j] += (b - j) * run.gpus
        whole[k][i + 1] += run.gpus
        whole[k][j] -= run.gpus
    return {k: [r2(w + p) for w, p in zip(accumulate(whole[k]), part[k])][:n] for k in part}


def usage_answer(runs, stored, grouper, now, span, since, coverage_from):
    """GET /api/usage. ``span``: the days asked for, see span_of.

    ``runs``: mine alive at or after ``since`` (a local midnight, see usage_since). ``stored``: the rows
    of usage_daily from usage_first_day on. ``coverage_from``: since when the panel knows all jobs,
    None when it does not. Days the runs cover are added up afresh, the others come from the
    stored rows, and a day in neither is null: half a day would look like a bad one. ``today`` is null
    when the days are over.

    ``previous`` are the days before, up to the same time (see span_of). It is null unless all of its days are
    known: part of a period is not a period. ``previous.whole_gpu_hours`` has what came after that time as well,
    up to the first day asked for: whoever adds up the days that a page shows comes to that."""
    names, table = [day_name(t) for t in _day_edges(span.end, span.days)[:-1]], _usage_table(stored)
    first, over = day_start(span.end, 1 - span.days), span.end < now
    # From here on the runs know better than the stored rows.
    covered = None if coverage_from is None else _next_midnight(max(since, coverage_from))
    if covered is not None and not over:
        covered = min(covered, day_start(now))  # today in any case
    if covered is not None and covered > span.end:
        covered = None
    if covered is not None:
        fresh = _usage_table(usage_days(runs, (), span.end, days_from(covered, span.end), grouper))
        table.update(_measured_again(fresh, table))
    earlier = _usage_before(runs, table, grouper, span, covered)
    hours_from = None if covered is None else max(covered, first, day_start(span.end, 1 - HOUR_DAYS))
    return {"days": span.days, "now": _sec(now), "from": _sec(first), "to": int(span.end) if over else _sec(now),
            "coverage_from": _sec(coverage_from), "today": None if over else names[-1],
            "projects": _usage_projects(table, names, grouper),
            "hours": _usage_hours(runs, grouper, span.end, hours_from),
            "daily": [_usage_day(name, table.get(name)) for name in names],
            "totals": _period(table, names),
            "previous": dict(_period(earlier, sorted(earlier)), whole_gpu_hours=_whole_before(table, span, first))}


def _usage_before(runs, table, grouper, span, covered):
    """The rows of the days before those of ``span``, by day; empty unless all of them are known.

    The last of them ends at ``span.then``. It is added up from the runs when they cover it, else its stored
    figures are taken in proportion."""
    begin, end = day_start(span.then), day_start(span.then, 1)
    names = [day_name(day_start(span.then, i)) for i in range(1 - span.before, 1)]
    if not all(name in table for name in names):
        return {}
    if covered is not None and begin >= covered:
        last = _measured_again(_usage_table(usage_days(runs, (), span.then, 1, grouper)), table)[names[-1]]
    else:
        last = _part_of_day(table[names[-1]], (span.then - begin) / (end - begin))
    return dict({name: table[name] for name in names[:-1]}, **{names[-1]: last})


def _whole_before(table, span, first):
    """The GPU hours of the days before from their first one up to ``first``, None unless all of them are known."""
    day, hours = day_start(span.then, 1 - span.before), 0
    while day < first:
        rows = table.get(day_name(day))
        if rows is None:
            return None
        hours, day = hours + rows[""]["gpu_hours"], day_start(day, 1)
    return r2(hours)


def _usage_day(name, rows):
    """A day of the answer. ``util_by_project`` has the projects whose cards were sampled on it."""
    if rows is None:
        return dict(dict.fromkeys(USAGE_SUMS + ("util_hours", "peak_gpus")), day=name, by_project={}, util_by_project={})
    projects = {pid: r for pid, r in rows.items() if pid}
    return dict({k: rows[""][k] for k in USAGE_SUMS + ("util_hours", "peak_gpus")}, day=name,
                by_project={pid: r["gpu_hours"] for pid, r in projects.items()},
                util_by_project={pid: r["util_hours"] for pid, r in projects.items() if r["util_hours"] is not None})


def _usage_projects(table, names, grouper):
    """The projects of the period, each with its own totals."""
    rows = {}
    for name in names:
        for pid, row in table.get(name, {}).items():
            if pid:
                rows.setdefault(pid, []).append(row)
    heads = _project_list(rows, grouper, {pid: some[-1]["name"] for pid, some in rows.items()})
    return [dict(p, **_sum_usage(rows[p["id"]])) for p in heads]


def _usage_hours(runs, grouper, now, t0):
    """GPU hours for each hour since ``t0``, the start of the first day that the runs cover."""
    if t0 is None:
        return {"t0": None, "step": 3600, "groups": []}
    values = _hour_values(runs, now, t0, _grouped(grouper))
    return {"t0": _sec(t0), "step": 3600,
            "groups": [{"id": p["id"], "values": values[p["id"]]} for p in _project_list(values, grouper)]}


# ---------------------------------------------------------------------- the report


def num_text(value, digits=0):
    """"1,234.5", without zeros at the end. A half is rounded up, as the browser does it on the pages."""
    if value is None:
        return "—"
    text = "{:,.{}f}".format(value + math.copysign(1e-9, value), digits)
    return text.rstrip("0").rstrip(".") if digits else text


def hours_text(hours):
    """GPU hours: one decimal below 10, as on the page about the usage."""
    return num_text(hours, 0 if hours is None or abs(hours) >= 10 else 1)


def span_text(minutes):
    """A length of time as the pages write it: "19 分钟", "3.4 小时", "2 天"."""
    if minutes is None:
        return "—"
    if minutes < 1:
        return "不到 1 分钟"
    if minutes < 59.5:
        return "%d 分钟" % round(minutes)
    hours = minutes / 60.0
    if hours < 47.5:
        return "%s 小时" % num_text(hours, 1 if hours < 9.95 else 0)
    return "%s 天" % num_text(hours / 24, 1 if hours / 24 < 9.95 else 0)


def _day_text(name):
    """"2026-12-18" -> "12-18 周五"."""
    return "%s %s" % (name[5:], WEEKDAYS[datetime.date(*map(int, name.split("-"))).weekday()])


def _moment(t):
    return time.strftime("%m-%d %H:%M", time.localtime(t))


def change_pct(now, before):
    """How much more ``now`` is than ``before``, in percent; None without a basis."""
    return 100.0 * (now - before) / before if now is not None and before else None


def _against(now, before, name, whole=None, later=""):
    """"，比前 7 天的 14,517 少 7%", nothing without a basis. ``name``: what the days before are called.

    ``before`` can be what they had come to at the same time of their last day. Then it has to be said (``later``),
    and what they came to in the end as well (``whole``): that is what a reader finds who adds up the days."""
    pct, basis, end = change_pct(now, before), hours_text(before), ""
    if pct is None:
        return ""
    if whole is not None and hours_text(whole) != basis:
        end = "，%s总共 %s" % (name, hours_text(whole))
        name += later
    gap = " " if name[0].isdigit() else ""  # "比 10 月", but "比前 7 天"
    if abs(pct) < .5:
        return "，和%s%s的 %s 持平%s" % (gap, name, basis, end)
    return "，比%s%s的 %s %s %d%%%s" % (gap, name, basis, "多" if pct > 0 else "少", round(abs(pct)), end)


def _month_text(month, now):
    """"11 月". One that could be taken for a month of this year has its year, as on the page 用量."""
    (year, n), today = map(int, month.split("-")), datetime.date.fromtimestamp(now)
    old = 12 * (today.year - year) + today.month - n > 10
    return "%s%d 月" % ("%d 年 " % year if old else "", n)


def _days_text(first, last, now):
    """"12-14 至 12-20", with the years when that is long ago."""
    cut = 0 if datetime.date.fromtimestamp(now) - _date(first) > datetime.timedelta(330) else 5
    return first[cut:] if first == last else "%s 至 %s" % (first[cut:], last[cut:])


def _table(head, rows):
    """A Markdown table; the first column is text, the others are numbers."""
    def line(cells):
        return "| %s |" % " | ".join(str(c).replace("|", "\\|") for c in cells)
    return [line(head), "|---|%s" % ("---:|" * (len(head) - 1))] + [line(r) for r in rows]


def _report_totals(usage, span):
    t, p = usage["totals"], usage["previous"]
    if t["gpu_hours"] is None:
        return ["这段时间没有记录。"]
    out = ["- 用了 %s 卡时%s。闲时 %s，标准 %s。" % (
        hours_text(t["gpu_hours"]), _against(t["gpu_hours"], p["gpu_hours"], *_before(usage, span)),
        hours_text(t["spot_hours"]), hours_text(t["reserved_hours"]))]
    if t["util_pct"] is not None:
        used = [d for d in usage["daily"] if d["gpu_hours"]]
        measured = [d for d in used if d["util_hours"] is not None]
        part, of = "，" if len(measured) == len(used) else "，只有 %d 天有采样。" % len(measured), _worked(usage)
        out.append("- 平均利用率 %s%%%s用上 %s 卡时，没用上 %s 卡时%s。" % (
            num_text(100 * of.share), part, hours_text(of.used), hours_text(of.unused),
            "" if of.cards is None else "，合 %s 张卡" % _cards_text(of.cards)))
    ends = ["%s %s 个" % (word, num_text(t[k])) for k, word in _ENDS if t[k] is not None]
    if t["never_started"]:  # of those that failed, which come last
        ends.append("都没开跑" if t["never_started"] == t["failed"] > 1 else (
            "其中 %s 个没开跑" % num_text(t["never_started"]) if t["failed"] > 1 else "没开跑"))
    out.append("- 开跑 %s 个，%s。最多同时用 %s 张卡。" % (num_text(t["runs"]), "，".join(ends), num_text(t["peak_gpus"])))
    missing = sum(1 for d in usage["daily"] if d["gpu_hours"] is None)
    if missing:
        out.append("- 有 %d 天没有记录，没算在内。" % missing)
    return out


# How runs end, in the order of the report.
_ENDS = (("finished", "跑完"), ("reclaimed", "被收回"), ("stopped", "停掉"), ("failed", "失败"))


def _before(usage, span):
    """What the days before are called, what they came to, and what their name gets for the same time of theirs."""
    whole = usage["previous"]["whole_gpu_hours"]
    if span.month:
        return _month_text(day_name(span.then)[:7], usage["now"]), whole, "同期"
    if span.days > 1:
        return "前 %d 天" % span.days, whole, "同一时刻"
    return "前一天" if usage["today"] is None else "昨天", whole, "同一时刻"


Worked = namedtuple("Worked", "share used unused cards")


def _worked(usage, pid=None):
    """What came of the card hours, all of them or those of one project: the ``share`` of them in which a card
    computed, the hours ``used`` and ``unused``, and as how many ``cards`` that never do anything the unused ones come.

    None without samples. Days without any say nothing about it, and when they are most of the hours ``cards`` is None.
    The page about the usage works these out in the same way (scopeOf and idleOf in js/pages/usage.js), and both
    are read side by side."""
    known = [d for d in usage["daily"] if d["gpu_hours"] is not None]
    held = [(d["gpu_hours"], d["util_hours"]) if pid is None else
            (d["by_project"].get(pid, 0), d["util_by_project"].get(pid)) for d in known]
    total, base = sum(h for h, _ in held), sum(h for h, used in held if used is not None)
    if not base:
        return None
    if base > total * .99:
        base = total
    used = sum(u for _, u in held if u is not None)
    unused = base - used
    if base == total and unused >= 10:  # so that the two add up as they are printed
        unused = math.floor(total + .5) - math.floor(used + .5)
    hours = sum(_known_hours(d["day"], usage) for d in known)
    return Worked(used / base, used, unused, total / hours * (1 - used / base) if base > total / 2 and hours else None)


def _known_hours(day, usage):
    """The hours of a day of the usage that are on record: today ends now, and may begin with the records."""
    start = _midnight(_date(day))
    end = min(day_start(start, 1), usage["now"])
    if day == usage["today"] and usage["coverage_from"] is not None:
        start = max(start, usage["coverage_from"])
    return max(0.0, end - start) / HOUR


def _cards_text(cards):
    """A mean number of cards: "0.4", "3.0", "23"."""
    return "<0.1" if 0 < cards < .05 else "%.1f" % (cards + 1e-9) if cards < 9.95 else num_text(cards)


def _report_projects(usage):
    ends = [(k, word) for k, word in _ENDS if any(p[k] is not None for p in usage["projects"])]
    rows = []
    for p in sorted(usage["projects"], key=lambda p: -p["gpu_hours"]):
        of = _worked(usage, p["id"])
        rows.append([p["name"], hours_text(p["gpu_hours"]), "—" if of is None else "%s%%" % num_text(100 * of.share),
                     "—" if of is None or of.cards is None else "%s 张" % _cards_text(of.cards)]
                    + [num_text(p[k]) for k, _ in ends])
    if not rows:
        return []
    return ["", "## 按项目", ""] + _table(["项目", "卡时", "平均利用率", "没用上"] + [word for _, word in ends], rows)


def _report_days(usage):
    """The best and the worst day; today is not over and would always be the worst."""
    whole = [d for d in usage["daily"] if d["gpu_hours"] is not None and d["day"] != usage["today"]]
    if len(whole) < 2:
        return []
    best, worst = max(whole, key=lambda d: d["gpu_hours"]), min(whole, key=lambda d: d["gpu_hours"])
    if best is worst:
        return ["", "## 每天", "", "- 每天都是 %s 卡时。" % hours_text(best["gpu_hours"])]
    return ["", "## 每天", "", "- 最多：%s，%s 卡时。" % (_day_text(best["day"]), hours_text(best["gpu_hours"])),
            "- 最少：%s，%s 卡时。" % (_day_text(worst["day"]), hours_text(worst["gpu_hours"]))]


def _report_waves(found, names, lately, account):
    if not found:
        return ["", "## 回收潮", "", "%s没有。" % lately]
    worst = max(found, key=lambda w: w["gpus"])
    gpus, mine = (sum(w[k] for w in found) for k in ("gpus", "mine_gpus"))
    whose = "" if not account else "，没有我的" if not mine else "，全是我的" if mine == gpus else (
        "，其中我的 %s 张" % num_text(mine))
    return ["", "## 回收潮", "",
            "- %s%d 次，收回 %s 张%s。" % (lately and lately + "有 ", len(found), num_text(gpus), whose),
            "- 最大的一次：%s，%s，%s 张。" % (_moment(worst["t"]), names.get(worst["cluster"], worst["cluster"]),
                                       num_text(worst["gpus"]))]


def _report_clusters(spot, lately, over):
    """``over``: the days are, so what a cluster is like now does not belong here."""
    rows = []
    for c in spot["clusters"]:
        if c["kind"] != "computing":
            continue
        # A run or two are no rule.
        kept = c["survival"]["s60"] if c["survival"]["n"] >= MIN_WAITS else None
        starts, taken = (num_text(sum(h[i] for h in c["hourly"])) for i in (1, 3))
        rows.append((c["display_name"], starts, taken, span_text(c["wait"]["p50"]),
                     "—" if kept is None else "%d%%" % round(100 * kept)) + (() if over else (c["mood_text"],)))
    if not rows:
        return []
    head = ("集群", "开跑张数", "被收回张数", "要 1 张的请求一般等", "1 小时后没被收回") + (() if over else ("现在",))
    # That is how survival() counts: what ended in another way is no loss, and leaves the count at its end.
    return ["", "## 集群对比", "", "所有人的闲时卡%s。没被收回的比例里，跑完和停掉的只算到结束那一刻。" % (
        lately and "，" + lately), ""] + _table(head, rows)


def report_hours(now, span, retention_days):
    """The window of /api/spot for a report, up to ``span.end``: every hour of the clock since the first midnight, or
    as far as the runs go back. 0 when they do not go back to these days at all."""
    whole = int((span.end - day_start(span.end, 1 - span.days)) // HOUR) + 1
    return max(0, min(whole, 24 * retention_days + int((span.end - now) // HOUR)))


def report_answer(usage, spot, span, coverage_from, account=True):
    """GET /api/report: a text to paste into a message, made of the answers of /api/usage and of
    /api/spot at ``span.end`` with report_hours, None when the runs do not go back so far. It names
    projects and clusters, no accounts.

    ``coverage_from``: since when everybody's runs are known, None before anything is. ``account``: whether
    it is known who I am."""
    days, over, start = usage["daily"], usage["today"] is None, usage["from"]
    title = _month_text(span.month, usage["now"]) if over and span.month else (
        _days_text(days[0]["day"], days[-1]["day"], usage["now"]))
    lines = ["# 算力小结：%s" % title, ""] + _report_totals(usage, span) + _report_projects(usage) + _report_days(usage)
    if spot is not None and coverage_from is not None and coverage_from < span.end:
        # The runs may not go back as far as the usage; then it has to be said how far. The two answers
        # are a few seconds apart.
        since = max(coverage_from, spot["now"] - spot["hours"] * HOUR)
        lately = "" if since <= start + 60 else (
            "%s 以后" % _moment(since) if over else "近 %s" % span_text((spot["now"] - since) / 60))
        names = {c["name"]: c["display_name"] for c in spot["clusters"]}
        lines += _report_waves([w for w in spot["waves"] if w["t"] >= start], names, lately, account)
        lines += _report_clusters(spot, lately, over)
    if any("收回" in line for line in lines):
        lines += ["", "平台不说明任务为什么失败。闲时任务开跑以后失败的都算被收回，其中可能有程序自己出错的。"]
    return {"days": usage["days"], "from": start, "to": usage["to"], "markdown": "\n".join(lines) + "\n"}
