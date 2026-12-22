"""The estimators are checked twice: on small cases worked out by hand, and against the plain
definition, counted minute by minute, on random runs that hold every odd record there is."""

import contextlib
import datetime
import json
import math
import os
import random
import time
import unittest
from fractions import Fraction

from _util import NOW

from scpanel import analytics as a
from scpanel.metrics import percentile
from scpanel.projects import Grouper
from scpanel.store import Run

ME, YOU = "L900000001", "L900000002"
A, B, DEBUG = "gpu-cluster-a", "gpu-cluster-b", "debug-cluster-a"
MIN, HOUR, DAY = 60.0, 3600.0, 86400.0
ENDLESS = float("inf")
RULES = [{"id": "agent", "name": "Agent RL", "prefixes": ["agent-"], "slot": 0},
         {"id": "rm", "name": "奖励模型", "prefixes": ["rm-"], "slot": 1},
         {"id": "eval", "name": "评测", "prefixes": ["eval-"], "slot": 3}]


def run(name, created=None, started=None, ended=None, phase=None, gpus=1, quota="SPOT", cluster=A, user=ME,
        label="agent-1"):
    """One run; the times are minutes from NOW, so those that are over are negative.

    The phase follows from the times: a run that started and ended was reclaimed."""
    if phase is None:
        phase = "queued" if ended is None and started is None else "running" if ended is None else "failed"

    def at(minutes):
        return None if minutes is None else NOW + minutes * MIN
    return Run(name + ":u1", name, "u1", label, user, cluster, cluster.replace("-", "_"), quota, gpus, 0, 1,
               at(created), at(started), at(ended), phase)


def grouper(runs=()):
    g = Grouper(RULES)
    g.fit([r for r in runs if r.user == ME], NOW)
    return g


def random_runs(seed, n=90, days=3):
    """Runs on whole minutes that began in the last ``days`` days: in the queue, at work, over in every way, and
    records that contradict themselves."""
    rnd, out = random.Random(seed), []
    for i in range(n):
        created = -rnd.randrange(days * 1440)
        started = created + rnd.choice((0, 1, 7, rnd.randrange(400), rnd.randrange(400)))
        ended = started + (rnd.randrange(1800) if rnd.random() < .7 else rnd.choice((0, 1, 4, 5, 6)))
        phase = rnd.choice(("failed", "failed", "succeeded", "stopped", "deleted", "unknown"))
        if rnd.random() < .15:  # given up in the queue
            started = None
        elif started > 0:
            started, ended, phase = None, None, "queued"
        elif ended > 0:
            ended, phase = None, rnd.choice(("running", "running", "recovering", "stopping"))
        if ended is not None and ended > 0:
            ended = 0
        odd = rnd.random()
        if odd < .04:
            created = None
        elif odd < .08 and ended is not None:
            ended = (created if started is None else started) - 30
        elif odd < .11 and started is not None:
            started = created - 10 if ended is None or created - 10 <= ended else started
        elif odd < .14 and phase not in ("queued", "running", "recovering", "stopping"):
            ended = None
        out.append(run("pt-%03d" % i, created, started, ended, phase, rnd.choice((1, 1, 1, 2, 8, 0)),
                       "RESERVED" if rnd.random() < .15 else "SPOT", rnd.choice((A, B, B, DEBUG)),
                       ME if rnd.random() < .6 else YOU, rnd.choice(("agent-1", "rm-1", "eval-1", "", "7b"))))
    return out


def pick(rows, *keys):
    """The values of some keys of each dict."""
    return [tuple(r[k] for k in keys) for r in rows]


# The plain definitions, one moment at a time.


def end_of(r):
    if r.ended is None and r.phase in ("queued", "running", "recovering", "stopping", "starting"):
        return ENDLESS
    first = r.created if r.started is None else r.started
    return first if r.ended is None else r.ended if first is None else max(first, r.ended)


def holds(r, t):
    return r.started is not None and r.started <= t < end_of(r)


def waits(r, t):
    return r.created is not None and r.created <= t < (end_of(r) if r.started is None else r.started)


def taken_back(r):
    return r.phase == "failed" and r.quota == "SPOT" and r.started is not None


def minutes_held(r, t0, t1):
    """GPU hours between two whole minutes."""
    return sum(r.gpus for k in range(int((t1 - t0) // MIN)) if holds(r, t0 + k * MIN)) / 60.0


@contextlib.contextmanager
def zone(name):
    """The local time zone for the length of a block. Rules are written out (POSIX), so that no time
    zone data is needed."""
    if not hasattr(time, "tzset"):
        raise unittest.SkipTest("the time zone cannot be set here")
    old = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = old
        time.tzset()


LONDON = "GMT0BST,M3.5.0/1,M10.5.0"
SHANGHAI = "CST-8"
NO_MIDNIGHT = "XST3XDT,M10.2.0/0,M2.3.0/0"      # clocks go from 24:00 to 01:00 in October
TWO_MIDNIGHTS = "YST5YDT,M3.2.0/0,M11.1.0/1"    # and from 01:00 back to 00:00 in November


def local(year, month, day, hour=0, minute=0):
    return datetime.datetime(year, month, day, hour, minute).timestamp()


class DayTests(unittest.TestCase):
    def test_a_day_has_24_hours_most_of_the_time(self):
        noon = local(2026, 12, 7, 12)
        self.assertEqual(a.day_start(noon), local(2026, 12, 7))
        self.assertEqual(a.day_start(noon, -1), local(2026, 12, 6))
        self.assertEqual(a.day_start(noon, 30), local(2027, 1, 6))
        self.assertEqual(a.day_start(a.day_start(noon)), a.day_start(noon))
        self.assertEqual(a.day_start(a.day_start(noon) - 1), local(2026, 12, 6))
        self.assertEqual(a.day_name(noon), "2026-12-07")
        self.assertEqual(a._day_edges(noon, 2), [local(2026, 12, 6), local(2026, 12, 7), local(2026, 12, 8)])

    def test_the_clocks_change(self):
        for name, day, hours in ((LONDON, (2026, 3, 29), 23), (LONDON, (2026, 10, 25), 25),
                                 (LONDON, (2026, 12, 7), 24), (SHANGHAI, (2026, 3, 29), 24),
                                 (NO_MIDNIGHT, (2026, 10, 11), 23), (TWO_MIDNIGHTS, (2026, 11, 1), 25)):
            with zone(name):
                noon = local(*day, hour=12)
                self.assertEqual((a.day_start(noon, 1) - a.day_start(noon)) / HOUR, hours, (name, day))
                self.assertEqual(a.day_name(a.day_start(noon)), "%d-%02d-%02d" % day)
                # Every moment of the day, the first and the last too, has the same start.
                begin, end = a.day_start(noon), a.day_start(noon, 1)
                self.assertEqual({a.day_start(t) for t in (begin, begin + 1, begin + 90 * MIN, end - 1)}, {begin})
                self.assertEqual(a.day_start(begin - 1, 1), begin)

    def test_days_between(self):
        noon = local(2026, 12, 7, 12)
        for t, days in ((noon, 1), (local(2026, 12, 7), 1), (local(2026, 12, 7) - 1, 2), (local(2026, 12, 1, 23), 7)):
            self.assertEqual(a.days_from(t, noon), days)
        with zone("Europe/London"):  # one of these days had 23 hours
            self.assertEqual(a.days_from(local(2026, 3, 28, 12), local(2026, 3, 30, 11)), 3)

    def test_the_same_time_some_days_ago(self):
        def before(now, days):
            return a._same_time(datetime.date.fromtimestamp(now) - datetime.timedelta(days), now)
        with zone(LONDON):
            # 27 October 09:00 is nine hours into a day; so is 09:00 one week earlier, before the change.
            now = local(2026, 10, 27, 9)
            self.assertEqual(before(now, 7), local(2026, 10, 20, 9))
            # A quarter to midnight at the end of a 25 h day: the days before have no 24.75th hour. It is the
            # end of that day and not the first moment of the next, which is another day.
            late = local(2026, 10, 25, 23, 45)
            for days in (1, 2, 7):
                then = before(late, days)
                self.assertEqual(a.day_name(then), "2026-10-%d" % (25 - days))
                self.assertAlmostEqual(then, local(2026, 10, 26 - days), delta=.01)

    def test_hours_of_the_clock(self):
        for name in (LONDON, SHANGHAI, "IST-5:30", "NPT-5:45"):
            with zone(name):
                t = local(2026, 12, 7, 15, 59) + 59.9
                self.assertEqual(a._hour_start(t), local(2026, 12, 7, 15), name)
                self.assertEqual(a._hour_start(local(2026, 12, 7, 15)), local(2026, 12, 7, 15), name)


class SpanTests(unittest.TestCase):
    """The days that a report is about, and those they are compared with."""
    now = local(2026, 12, 22, 10, 30)

    def told(self, now=None, **which):
        """``(first day, last day, those before, when each of the two ends)``; the end of a whole day is 24:00."""
        now = now or self.now
        s = a.span_of(now, **which)

        def days(end, n):
            clock = end - a.day_start(end)
            return (a.day_name(a.day_start(end, 1 - n))[5:], a.day_name(end)[5:],
                    "24:00" if a.day_start(end, 1) - end < .01 else "%02d:%02d" % (clock // 3600, clock % 3600 // 60))
        return days(s.end, s.days), days(s.then, s.before)

    def test_the_last_days(self):
        self.assertEqual(self.told(days=7), (("12-16", "12-22", "10:30"), ("12-09", "12-15", "10:30")))
        self.assertEqual(self.told(days=1), (("12-22", "12-22", "10:30"), ("12-21", "12-21", "10:30")))
        self.assertEqual(a.span_of(self.now, days=7), a.Span(7, self.now, 7, local(2026, 12, 15, 10, 30), None))

    def test_a_month(self):
        # One that is over is compared with the whole month before, whatever its length is.
        self.assertEqual(self.told(month="2026-11"), (("11-01", "11-30", "24:00"), ("10-01", "10-31", "24:00")))
        self.assertEqual(self.told(month="2026-03"), (("03-01", "03-31", "24:00"), ("02-01", "02-28", "24:00")))
        # The month so far with that before up to the same day and time, or all of it when it had no such day.
        self.assertEqual(self.told(month="2026-12"), (("12-01", "12-22", "10:30"), ("11-01", "11-22", "10:30")))
        self.assertEqual(self.told(local(2026, 12, 31, 9), month="2026-12"),
                         (("12-01", "12-31", "09:00"), ("11-01", "11-30", "24:00")))
        self.assertEqual(self.told(local(2027, 1, 1, 9), month="2027-01"),
                         (("01-01", "01-01", "09:00"), ("12-01", "12-01", "09:00")))
        for text in ("2026-11", "2026-3"):
            self.assertEqual(a.span_of(self.now, month=text).month, "2026-%02d" % int(text[5:]))

    def test_two_dates(self):
        self.assertEqual(self.told(first="2026-12-14", last="2026-12-20"),
                         (("12-14", "12-20", "24:00"), ("12-07", "12-13", "24:00")))
        self.assertEqual(self.told(first="2026-12-21", last="2026-12-21"),
                         (("12-21", "12-21", "24:00"), ("12-20", "12-20", "24:00")))
        # Up to today, or to a day that has not begun: it is not over.
        for last in ("2026-12-22", "2026-12-27", "2030-01-01"):
            self.assertEqual(self.told(first="2026-12-21", last=last),
                             (("12-21", "12-22", "10:30"), ("12-19", "12-20", "10:30")))

    def test_the_clocks_change(self):
        with zone(LONDON):
            now = local(2026, 11, 3, 9)
            # The days have 23, 24 or 25 hours, and still each begins at midnight.
            self.assertEqual(self.told(now, month="2026-10"),
                             (("10-01", "10-31", "24:00"), ("09-01", "09-30", "24:00")))
            s = a.span_of(now, first="2026-10-25", last="2026-10-25")
            self.assertAlmostEqual(s.end - a.day_start(s.end), 25 * HOUR, delta=.01)
            self.assertAlmostEqual(s.then - a.day_start(s.then), 24 * HOUR, delta=.01)

    def test_what_cannot_be(self):
        def said(**which):
            with self.assertRaises(ValueError) as e:
                a.span_of(self.now, **which)
            return str(e.exception)
        for month in ("", "2026", "2026-13", "2026-00", "11", "2026-11-01", "二月", "1999-12"):
            self.assertEqual(said(month=month), "月份要写成 2026-11 这样", month)
        for first, last in (("2026-12-14", None), (None, "2026-12-14"), ("", ""), ("2026-02-30", "2026-12-14"),
                            ("12-14", "12-20"), ("0001-01-01", "2026-12-14")):
            self.assertEqual(said(first=first, last=last), "开始和结束的日期都要写成 2026-12-14 这样", (first, last))
        self.assertEqual(said(first="2026-12-20", last="2026-12-14"), "开始的日期比结束的晚")
        self.assertEqual(said(first="2026-12-23", last="2026-12-24"), "这些天还没到")
        self.assertEqual(said(month="2027-01"), "这些天还没到")
        # The calendar ends with this month, and with this day.
        self.assertEqual(said(month="9999-11"), "这些天还没到")
        self.assertEqual(said(month="9999-12"), "这些天还没到")
        self.assertEqual(said(first="9999-12-31", last="9999-12-31"), "这些天还没到")
        self.assertEqual(said(first="2025-11-17", last="2026-12-22"), "最多 400 天")
        self.assertEqual(a.span_of(self.now, first="2025-11-18", last="2027-12-22").days, 400)

    def test_what_somebody_asks_for(self):
        self.assertEqual(a.which_days(self.now, 7), {"days": 7})
        self.assertEqual(a.which_days(self.now, 7, "2026-11"), {"month": "2026-11"})
        self.assertEqual(a.which_days(self.now, 7, None, "2026-12-14", "2026-12-20"),
                         {"first": "2026-12-14", "last": "2026-12-20"})
        # One date alone is a mistake, and so is an empty one: neither may pass for the last seven days.
        for asked in (("2026-14",), ("",), ("2027-01",), (None, "2026-12-14"), (None, None, "2026-12-14"),
                      (None, "", "")):
            with self.assertRaises(ValueError):
                a.which_days(self.now, 7, *asked)


class SeriesTests(unittest.TestCase):
    def test_step(self):
        self.assertEqual([a.step_for(h) for h in (1, 6, 7, 24, 25, 72, 73, 168, 169, 336)],
                         [60, 60, 300, 300, 900, 900, 1800, 1800, 3600, 3600])

    def test_a_run_counts_from_its_start_up_to_its_end(self):
        s = a.series([run("x", -30, -20, -10, gpus=4)], NOW - 30 * MIN, NOW, 300, lambda r: "g")
        self.assertEqual([(t - NOW) / MIN for t in s["t"]], [-30, -25, -20, -15, -10, -5, 0])
        self.assertEqual(s["groups"], {"g": [0, 0, 4, 4, 0, 0, 0]})
        self.assertEqual(s["queued"], [4, 4, 0, 0, 0, 0, 0])

    def test_the_grid(self):
        t0 = NOW - 1000
        self.assertEqual(a._grid(t0, NOW, 300), [t0, NOW - 900, NOW - 600, NOW - 300, NOW])
        # The ends stay, and what would be the same whole second as one of them goes.
        self.assertEqual(a._grid(NOW - 300.4, NOW + .4, 300), [NOW - 300.4, NOW + .4])
        self.assertEqual(a._grid(NOW, NOW, 300), [NOW])
        for now in (NOW + 17.25, NOW + 299.9, NOW + .2):
            t = a.series([], now - HOUR, now, 60, None)["t"]
            seconds = [round(x) for x in t]
            self.assertEqual((t[0], t[-1]), (now - HOUR, now))
            self.assertEqual(seconds, sorted(set(seconds)))

    def test_against_the_definition(self):
        for seed in range(12):
            runs = random_runs(seed)
            for t0, t1, step in ((NOW - 2 * DAY, NOW, 1800), (NOW - HOUR, NOW, 60),
                                 (NOW - 40 * HOUR, NOW - 3 * HOUR, 900)):
                s = a.series(runs, t0, t1, step, lambda r: r.cluster)
                for c in (A, B, DEBUG):
                    want = [sum(r.gpus for r in runs if r.cluster == c and holds(r, t)) for t in s["t"]]
                    self.assertEqual(s["groups"].get(c, [0] * len(want)), want, (seed, c))
                self.assertEqual(s["queued"], [sum(r.gpus for r in runs if waits(r, t)) for t in s["t"]])

    def test_one_moment(self):
        for seed in range(12):
            runs = random_runs(seed)
            for t in (NOW, NOW - 1, NOW - HOUR, NOW - DAY, NOW - 9 * DAY):
                self.assertEqual(a.gpus_at(runs, t), (sum(r.gpus for r in runs if holds(r, t)),
                                                      sum(r.gpus for r in runs if waits(r, t))))

    def test_gpu_hours(self):
        x = run("x", -200, -180, -60, gpus=2)
        self.assertEqual(a.gpu_hours([x], NOW - 2 * HOUR, NOW, lambda r: "g"), {"g": 2.0})
        for seed in range(6):
            runs, t0, t1 = random_runs(seed, days=1), NOW - 20 * HOUR, NOW - 90 * MIN
            got = a.gpu_hours(runs, t0, t1, lambda r: r.user)
            for user in (ME, YOU):
                self.assertAlmostEqual(got.get(user, 0), sum(minutes_held(r, t0, t1) for r in runs if r.user == user))


class DeltaTests(unittest.TestCase):
    def test_an_hour_ago(self):
        runs = [run("a", -300, -200, gpus=2), run("b", -300, -200, -30), run("c", -70, -10), run("d", -50, -40),
                run("e", -300, -200, -61), run("q", -90, gpus=4)]
        out = a.deltas(runs, [], NOW, NOW - HOUR)
        self.assertEqual(out, {"running_gpus_1h": 3, "queued_gpus_1h": 5, "gpu_hours_24h_prev": None, "util_1h": None})

    def test_the_day_before(self):
        runs = [run("a", -3000, -2900, gpus=2), run("b", -3000, -1500, -1410), run("c", -100, -90)]
        self.assertEqual(a.deltas(runs, [], NOW, NOW - 2 * DAY)["gpu_hours_24h_prev"], 49)
        self.assertEqual(a.deltas([], [], NOW, NOW - 2 * DAY)["gpu_hours_24h_prev"], 0)
        # A day that is not known in full says nothing, and neither does an hour.
        self.assertIsNone(a.deltas(runs, [], NOW, NOW - 2 * DAY + 1)["gpu_hours_24h_prev"])
        for since in (None, NOW - HOUR + 1):
            self.assertEqual(set(a.deltas(runs, [], NOW, since).values()), {None})

    def test_utilisation(self):
        def at(*points):
            return a.deltas([], [{"t": NOW + m * MIN, "util": util} for m, util in points], NOW, None)["util_1h"]
        self.assertEqual(at((-71, 10), (-62, 50), (-57, 60), (-1, 90)), 50)
        self.assertEqual(at((-62, None), (-57, 60)), 60)  # that round measured nothing
        self.assertEqual((at((-75, 10)), at((-74, 10)), at((-46, 20)), at((-45, 20))), (None, 10, 20, None))


class SeriesAnswerTests(unittest.TestCase):
    def setUp(self):
        self.runs = [run("m1", -300, -200), run("m2", -300, -200, -100, gpus=2, label="rm-1", cluster=B),
                     run("m3", -90, gpus=4), run("y1", -300, -50, gpus=8, user=YOU, quota="RESERVED"),
                     run("d1", -300, -299, -298, cluster=DEBUG, quota="RESERVED")]
        self.g = grouper(self.runs)

    def answer(self, by, scope="mine", hours=6, now=NOW):
        return a.series_answer(self.runs, self.g, now, hours, by, scope, ME)

    def test_by_project(self):
        out = self.answer("project", "all")
        self.assertEqual((out["scope"], out["by"], out["step"]), ("mine", "project", 60))
        self.assertEqual(pick(out["groups"], "id", "name", "slot"), [("agent", "Agent RL", 0), ("rm", "奖励模型", 1)])
        values = [g["values"] for g in out["groups"]]
        self.assertEqual([(v[0], max(v), v[-1]) for v in values], [(0, 1, 1), (0, 2, 0)])
        self.assertEqual((out["t"][0], out["t"][-1]), (NOW - 6 * HOUR, NOW))
        self.assertEqual((out["from"], out["to"], out["now"]), (NOW - 6 * HOUR, NOW, NOW))
        self.assertEqual({len(g["values"]) for g in out["groups"]} | {len(out["queued"])}, {len(out["t"])})
        self.assertEqual(out["queued"][-1], 4)

    def test_the_last_point_is_now(self):
        self.runs.append(run("last", -10, 0))
        self.assertEqual(self.answer("cluster")["groups"][0]["values"][-2:], [1, 2])
        for now in (NOW + .3, NOW + 59.7):
            out = self.answer("cluster", now=now)
            self.assertEqual((out["t"][-1], out["now"], out["t"][0]), (round(now), round(now), round(now) - 6 * 3600))
            self.assertEqual((out["from"], out["to"]), (out["t"][0], out["t"][-1]))

    def test_colours_stay(self):
        every = self.answer("cluster", "all")["groups"]
        self.assertEqual(pick(every, "id", "name", "slot"), [
            (A, "gpu_cluster_a", 0), (B, "gpu_cluster_b", 1), (DEBUG, "debug_cluster_a", 2)])
        # In the last hour cluster b has no GPUs of mine, and a debug job that has only just been asked for has none.
        self.runs[-1] = run("d1", -5, -4, cluster=DEBUG, quota="RESERVED")
        self.assertEqual(pick(self.answer("cluster", hours=1)["groups"], "id", "slot"), [(A, 0), (DEBUG, 2)])

    def test_by_quota(self):
        out = self.answer("quota", "all")["groups"]
        self.assertEqual(pick(out, "id", "name", "slot"), [("SPOT", "闲时", 0), ("RESERVED", "标准", 1)])
        self.assertEqual([g["values"][-1] for g in out], [1, 8])
        self.runs = [run("u", -10, -5, quota="UNKNOWN"), run("r", -10, -5, quota="RESERVED")]
        self.assertEqual(pick(self.answer("quota")["groups"], "id", "name", "slot"),
                         [("RESERVED", "标准", 1), ("UNKNOWN", "未知", 2)])


class WaveTests(unittest.TestCase):
    def lost(self, *minutes, **kw):
        return [run("w%d" % i, m - 60, m - 50, m, **kw) for i, m in enumerate(minutes)]

    def test_joined(self):
        # 4.9 minutes apart belong together, five do not.
        got = a.waves(self.lost(-60, -55.1, -50.2, -45.3, -40.4), NOW, NOW - DAY)
        self.assertEqual(pick(got, "cluster", "gpus", "jobs", "t", "t_end"),
                         [(A, 5, 5, NOW - 60 * MIN, NOW - 40.4 * MIN)])
        self.assertEqual(a.waves(self.lost(-60, -55, -54, -53, -52), NOW, NOW - DAY), [])
        self.assertEqual(len(a.waves(self.lost(-60, -55, -54, -53, -52), NOW, NOW - DAY, min_gpus=4)), 1)

    def test_gpus_count_not_jobs(self):
        self.assertEqual(a.waves(self.lost(-10, -9, -8, -7), NOW, NOW - DAY), [])
        got = a.waves(self.lost(-10, -9, gpus=4), NOW, NOW - DAY)
        self.assertEqual(pick(got, "gpus", "jobs"), [(8, 2)])
        self.assertEqual(a.waves(self.lost(-10, -9, -8, -7, -6, -5, gpus=0), NOW, NOW - DAY), [])

    def test_a_share_of_the_cluster(self):
        """Where a hundred GPUs are at work a few are taken back all the time: seven within some minutes are no
        wave there, and five are one where fifty are."""
        for lost, others, there in ((7, 93, 0), (8, 92, 1), (5, 57, 1), (5, 58, 0), (4, 0, 0)):
            busy = [run("b%d" % i, -300, -200, gpus=1) for i in range(others)]
            got = a.waves(self.lost(*[-9 + i / 10.0 for i in range(lost)]) + busy, NOW, NOW - DAY)
            self.assertEqual(pick(got, "gpus"), [(lost,)] * there, (lost, others))
        # Only spot GPUs count, those of this cluster, and those that were there just before.
        five = self.lost(-9, -9, -9, -9, -9)
        for kw in ({"quota": "RESERVED"}, {"cluster": B}, {"started": -8}, {"ended": -30, "phase": "succeeded"}):
            busy = [run("b%d" % i, -300, **dict({"started": -200}, **kw)) for i in range(99)]
            self.assertEqual(len(a.waves(five + busy, NOW, NOW - DAY)), 1, kw)
            self.assertEqual(a.waves(five + busy + [run("big", -300, -200, gpus=64)], NOW, NOW - DAY), [], kw)

    def test_only_what_was_taken_back(self):
        for kw in ({"phase": "stopped"}, {"phase": "succeeded"}, {"quota": "RESERVED"}, {"phase": "deleted"}):
            self.assertEqual(a.waves(self.lost(-5, -5, -5, -5, -5, **kw), NOW, NOW - DAY), [], kw)
        never = [run("n%d" % i, -9, None, -5) for i in range(5)]  # failed in the queue
        self.assertEqual(a.waves(never, NOW, NOW - DAY), [])

    def test_mine_and_projects(self):
        runs = self.lost(-9, -8, -8, gpus=2) + self.lost(-9, -7, user=YOU) + self.lost(-6, label="rm-1", gpus=3)
        got = a.waves(runs, NOW, NOW - DAY, me=ME, project=a._project_of(grouper(runs), ME))
        self.assertEqual(pick(got, "gpus", "jobs", "mine_gpus", "mine_jobs", "projects"),
                         [(11, 6, 9, 4, {"agent": 6, "rm": 3})])
        self.assertEqual(pick(a.waves(runs, NOW, NOW - DAY), "mine_gpus", "projects"), [(0, {})])

    def test_a_wave_still_open_at_the_start_of_the_window(self):
        runs = self.lost(-70, -66, -62, -58, -54)
        self.assertEqual(a.waves(runs, NOW, NOW - HOUR)[0]["t"], NOW - 70 * MIN)
        self.assertEqual(a.waves(runs, NOW, NOW - 53 * MIN), [])
        self.assertEqual(len(a.waves(runs, NOW, NOW - 54 * MIN)), 1)

    def together(self, runs, since=NOW - DAY, **kw):
        """The waves as ``(begin, end, GPUs)``, in minutes from NOW."""
        return [((w["t"] - NOW) / MIN, (w["t_end"] - NOW) / MIN, w["gpus"]) for w in a.waves(runs, NOW, since, **kw)]

    def test_those_that_follow_closely_are_one(self):
        """As the pages have it (js/core/waves.js wavesOf): what begins less than ten minutes after the end of the last
        one goes on with it, as long as the whole is not longer than half an hour."""
        first = self.lost(-100, -99, gpus=4)
        for begin, there in ((-89.1, [(-100, -88, 16)]), (-89, [(-100, -99, 8), (-89, -88, 8)])):
            self.assertEqual(self.together(first + self.lost(begin, -88, gpus=4)), there, begin)
        # A row of them eight minutes apart: the fourth ends after 24 minutes, the fifth after 32.
        row = [r for i in range(5) for r in self.lost(-100 + 8 * i, gpus=5)]
        self.assertEqual(self.together(row), [(-100, -76, 20), (-68, -68, 5)])
        # Exactly half an hour is not longer than that.
        some = self.lost(-100, -91, -82, -76, gpus=5)
        self.assertEqual(self.together(some + self.lost(-70, gpus=5)), [(-100, -70, 25)])
        self.assertEqual(self.together(some + self.lost(-69.9, gpus=5)), [(-100, -76, 20), (-69.9, -69.9, 5)])
        # What was too few to be a wave does not join two others, and neither does one of another cluster.
        self.assertEqual(self.together(self.lost(-100, gpus=5) + self.lost(-92, gpus=4) + self.lost(-84, gpus=5)),
                         [(-100, -100, 5), (-84, -84, 5)])
        self.assertEqual(self.together(self.lost(-100, gpus=5) + self.lost(-95, gpus=5, cluster=B)),
                         [(-100, -100, 5), (-95, -95, 5)])

    def test_the_whole_of_what_belongs_together(self):
        runs = self.lost(-100, -99, gpus=3) + self.lost(-92, gpus=5, user=YOU) + self.lost(-84, gpus=6, label="rm-1")
        runs += self.lost(-83, gpus=1)
        got = a.waves(runs, NOW, NOW - DAY, me=ME, project=a._project_of(grouper(runs), ME))
        self.assertEqual(got, [{"cluster": A, "t": NOW - 100 * MIN, "t_end": NOW - 83 * MIN, "gpus": 18, "jobs": 5,
                                "mine_gpus": 13, "mine_jobs": 4, "projects": {"agent": 7, "rm": 6}}])

    def test_nothing_is_left_to_join(self):
        """In whole seconds, as the answers have them."""
        runs = self.lost(-100, gpus=5) + [r._replace(ended=NOW - 100 * MIN + s) for s in (599.6, 599.4)
                                          for r in self.lost(-90, gpus=5)]
        rows = a._wave_rows(a.waves(runs[:2], NOW, NOW - DAY))
        self.assertEqual([w["t"] - NOW + 6000 for w in rows], [0, 600])
        rows = a._wave_rows(a.waves(runs[:1] + runs[2:], NOW, NOW - DAY))
        self.assertEqual([(w["t"] - NOW + 6000, w["t_end"] - NOW + 6000) for w in rows], [(0, 599)])

    def test_a_window_does_not_cut_them(self):
        """Which belong together does not depend on where a page begins to look."""
        row = [r for i in range(12) for r in self.lost(-100 + 8 * i, gpus=5)]
        every = self.together(row)
        self.assertEqual([w[:2] for w in every], [(-100, -76), (-68, -44), (-36, -12)])
        for minutes in (90, 77, 76, 75, 50, 40, 12, 11):
            self.assertEqual(self.together(row, NOW - minutes * MIN), [w for w in every if w[1] >= -minutes], minutes)

    def one_after_another(self, raw):
        """Waves as ``(begin, cluster, end, GPUs, runs)`` with those together that the pages would join."""
        out = []
        for t, cluster, end, gpus, n in sorted(raw):
            last = max((w for w in out if w[1] == cluster), default=None)
            if last and t - last[2] < 600 and end - last[0] <= 1800:
                out[out.index(last)] = (last[0], cluster, end, last[3] + gpus, last[4] + n)
            else:
                out.append((t, cluster, end, gpus, n))
        return sorted(out)

    def test_against_joining_any_two(self):
        found = 0
        for seed in range(30):
            runs = random_runs(seed, n=140, days=1)
            if seed % 2:  # a cluster where many more are at work
                runs += [run("busy%d" % i, -1500, -1440 + 70 * i, phase="running", gpus=8, cluster=B) for i in range(20)]
            for now in (NOW, NOW - 7 * HOUR):
                since, want = now - 12 * HOUR, []
                for lost in self.joined([r for r in runs if taken_back(r) and r.gpus and end_of(r) <= now]):
                    ends = [end_of(r) for r in lost]
                    held = sum(r.gpus for r in runs if r.cluster == lost[0].cluster and r.quota == "SPOT"
                               and holds(r, min(ends) - 1))
                    if sum(r.gpus for r in lost) >= max(5, .08 * held) and max(ends) >= since - 3 * HOUR:
                        want.append((min(ends), lost[0].cluster, max(ends), sum(r.gpus for r in lost), len(lost)))
                got = pick(a.waves(runs, now, since), "t", "cluster", "t_end", "gpus", "jobs")
                self.assertEqual(got, [w for w in self.one_after_another(want) if w[2] >= since], seed)
                found += len(got)
        self.assertGreater(found, 50)

    def test_what_is_needed(self):
        """With the runs since waves_since() the waves are the same as with all there are."""
        found = 0
        for seed in range(12):
            runs = random_runs(seed, n=900, days=6)
            project = a._project_of(grouper(runs), ME)
            for hours in (1, 6, 24):
                since = NOW - hours * HOUR
                lately = [r for r in runs if end_of(r) >= a.waves_since(since)]
                got = a.waves(lately, NOW, since, me=ME, project=project)
                self.assertEqual(got, a.waves(runs, NOW, since, me=ME, project=project), (seed, hours))
                found += len(got)
        self.assertGreater(found, 30)

    def joined(self, lost):
        """The runs in groups: any two of a cluster that ended less than five minutes apart are in the same."""
        groups = []
        for r in lost:
            near = [g for g in groups if any(q.cluster == r.cluster and abs(end_of(q) - end_of(r)) < 300 for q in g)]
            groups = [g for g in groups if g not in near] + [[r] + [q for g in near for q in g]]
        return groups


class CrashTests(unittest.TestCase):
    """What the notices make of it is tested with them."""

    def died(self, *ends, **kw):
        """Runs that were over two minutes after their start."""
        kw = dict({"label": "rm-1"}, **kw)
        return [run("%s-%s-%s" % (kw["label"], kw.get("user", ME)[-1], m), m - 9, m - 2, m, **kw) for m in ends]

    def others(self, n=60, dead=0, **kw):
        """Runs of others in the two days before, some of which died at once."""
        kw = dict({"user": YOU}, **kw)
        return [run("o%d" % i, -2000 - 20 * i, -1990 - 20 * i, -1987 - 20 * i if i < dead else -100, **dict(
            {} if i < dead else {"phase": "succeeded"}, **kw)) for i in range(n)]

    def answers(self, runs, hours=24):
        g = grouper(runs)
        return a.spot_answer(runs, g, NOW, hours, ME), a.runs_answer(runs, g, NOW, hours, "all", ME)

    def test_my_programs_that_crash_are_no_wave(self):
        for ago in (3, 200):  # now, and some hours ago
            runs = self.others() + self.died(*[-ago - i for i in range(8)])
            spot, table = self.answers(runs)
            self.assertEqual((spot["waves"], table["waves"]), ([], []), ago)
            self.assertNotEqual(spot["clusters"][0]["mood"], "reclaiming")
            # The same runs of somebody else: nobody can say why they ended.
            theirs = self.others() + self.died(*[-ago - i for i in range(8)], user=YOU)
            spot, table = self.answers(theirs)
            self.assertEqual((pick(spot["waves"], "gpus", "mine_gpus"), table["waves"]), ([(8, 0)], spot["waves"]), ago)
            self.assertEqual(spot["clusters"][0]["mood"] == "reclaiming", ago == 3)

    def test_what_others_lose_is_still_one(self):
        # Eight of mine died of themselves, and an hour later six of others were taken back.
        lost = [run("l%d" % i, -500, -400, -5 - i, user=YOU) for i in range(6)]
        runs = self.others() + self.died(*[-70 - i for i in range(8)]) + lost
        self.assertEqual(pick(self.answers(runs)[0]["waves"], "gpus", "mine_gpus"), [(6, 0)])
        # At the same time: then it is why mine ended, too.
        runs = self.others() + self.died(*[-5 - i for i in range(8)]) + lost
        self.assertEqual(pick(self.answers(runs)[0]["waves"], "gpus", "mine_gpus"), [(14, 8)])

    def test_where_many_die_at_once(self):
        # A third of all runs there do, so five in a row can be chance and eight cannot.
        for n, there in ((5, 1), (8, 0)):
            runs = self.others(60, 20) + self.died(*[-9 - i for i in range(n)])
            self.assertEqual(len(self.answers(runs)[0]["waves"]), there, n)

    def test_a_failed_run_without_an_end(self):
        lost = [run("l%d" % i, -500, -400, -5 - i, user=YOU) for i in range(6)]
        odd = [run("odd", -20, -7, None, "failed", label="rm-1"), run("later", -9, 9, 10, label="rm-1")]
        crash = a.crashes(self.others() + self.died(-30, -31, -32) + lost + odd, NOW, ME, lambda r: "rm")["rm"]
        self.assertEqual((len(crash.dead), len(crash.tried), crash.usual), (3, 3, 0))

    def test_without_an_account_or_the_projects(self):
        runs = self.others() + self.died(*[-9 - i for i in range(8)])
        self.assertEqual(len(a.waves(runs, NOW, NOW - DAY)), 1)
        self.assertEqual(len(a.spot_answer(runs, grouper(runs), NOW, 24, "")["waves"]), 1)
        # A run that names nobody is not mine because I have no name yet.
        self.assertEqual(a.crashes([r._replace(user="") for r in runs], NOW, "", lambda r: "rm"), {})

    def test_against_asking_at_every_death(self):
        found = 0
        for seed in range(20):
            runs = random_runs(seed, n=500, days=4)
            runs += self.died(*[-3000 - 7 * i for i in range(seed)]) + self.died(*[-600 - i for i in range(9)], label="eval-1")
            project = a._project_of(grouper(runs), ME)
            for since in (NOW - 4 * DAY, NOW - 11 * HOUR):
                want = set()
                for t in [r.ended for r in runs if r.user == ME and a.died_at_once(r) and since <= r.ended] + [NOW]:
                    for crash in a.crashes(self.known(runs, t), t, ME, project).values():
                        want |= {r.key for r in crash.dead if r.ended >= since}
                got = {r.key for r in a._crashed(runs, a._Traffic(runs, NOW), NOW, since, ME, project)}
                # A wave that went on after a death may explain it later on.
                self.assertLessEqual(got, want, seed)
                self.assertGreaterEqual(got, {k for k in want if k.startswith("eval-1")})
                found += len(got)
        self.assertGreater(found, 200)

    def test_only_where_enough_died_within_an_hour(self):
        """The others need no closer look. What died just before the window says why the first one in it did."""
        runs = self.others() + self.died(*[-5 - 70 * i for i in range(5)]) + self.died(-119, -130, -135, label="eval-1")
        every, project = a._Traffic(runs, NOW), a._project_of(grouper(runs), ME)
        for hours, want in ((1, []), (2, ["eval"]), (12, ["eval"])):
            programs = a._programs(runs, every, NOW, NOW - hours * HOUR, ME, project)
            self.assertEqual([pid for pid, _, _ in programs], want, hours)
        self.assertEqual([r.name for r in a._crashed(runs, every, NOW, NOW - 2 * HOUR, ME, project)], ["eval-1-1--119"])

    def test_what_a_wave_explains(self):
        """Against comparing every run with every wave."""
        found = 0
        for seed in range(10):
            rnd, runs, since = random.Random(seed), random_runs(seed, n=200), NOW - 2 * DAY
            for i in range(20):  # moments at which many are taken back
                at, where = -rnd.randrange(10, 2 * 1440), rnd.choice((A, B))
                ends = [at + rnd.choice((0, 1, 4.5, 5, 5.5, 9)) for _ in range(12)]
                runs += [run("w%d-%d" % (i, n), end - 40, end - rnd.choice((2, 30)), end, gpus=rnd.choice((1, 2)),
                             cluster=where, user=rnd.choice((ME, YOU, YOU))) for n, end in enumerate(ends)]
            own, every = [r for r in runs if r.user == ME and r.started is not None], a._Traffic(runs, NOW)
            times = [(c, ends[0][0] - 300, ends[-1][0] + 300)
                     for c, ends in every.bursts(since, a._Traffic(own, NOW))]
            left = [r for r in own if not (a.reclaimed(r) and any(
                r.cluster == c and begun < a._over(r, NOW) < over for c, begun, over in times))]
            self.assertEqual(a._Program(own, every, NOW, since).runs, sorted(left, key=lambda r: r.started), seed)
            found += len(own) - len(left)
        self.assertGreater(found, 200)

    def known(self, runs, t):
        """The runs as they were at ``t``."""
        return [r if r.ended is None or r.ended <= t else r._replace(ended=None, phase="running") for r in runs
                if r.started is not None and r.started <= t]

    def test_chance(self):
        self.assertAlmostEqual(a.at_least(3, 3, .5), .125)
        self.assertAlmostEqual(a.at_least(1, 2, .5), .75)
        self.assertAlmostEqual(a.at_least(0, 9, .1), 1)
        self.assertEqual(a.at_least(5, 9, 1.0), 1)
        # Against whole numbers, also where they no longer fit into a float.
        for k, n in ((2, 5), (30, 90), (290, 1200)):
            exact = Fraction(sum(self.choose(n, i) * 3 ** (n - i) for i in range(k, n + 1)), 4 ** n)
            self.assertAlmostEqual(a.at_least(k, n, .25), float(exact), 9)

    def choose(self, n, k):
        return math.factorial(n) // (math.factorial(k) * math.factorial(n - k))


def plain_km(durations, t, entered=None):
    """``entered``: the age from which on each of them was watched."""
    share, entered = 1.0, entered or [0] * len(durations)
    for x in sorted({s for s, event in durations if event and s <= t}):
        at_risk = sum(1 for (s, _), e in zip(durations, entered) if e <= x <= s)
        share *= 1 - sum(1 for s, event in durations if event and s == x) / float(at_risk)
    return share


class KaplanMeierTests(unittest.TestCase):
    def test_by_hand(self):
        # At 1: 1 of 5. At 2: 1 of 4, and the one last seen at 2 was still there. At 3: 1 of 2. The
        # last one never ends.
        curve = a.km([(2, False), (1, True), (5, False), (2, True), (3, True)])
        self.assertEqual([(t, round(s, 6)) for t, s in curve], [(0, 1), (1, .8), (2, .6), (3, .3)])
        self.assertEqual([round(a.share_at(curve, t), 6) for t in (0, .5, 1, 2.9, 3, 99)], [1, 1, .8, .6, .3, .3])
        self.assertEqual([a.time_of(curve, s) for s in (1, .8, .7, .6, .5, .3, .29, 0)],
                         [0, 1, 2, 2, 3, 3, None, None])

    def test_all_seen_is_the_share_that_is_left(self):
        curve = a.km([(t, True) for t in (4, 1, 3, 2)])
        self.assertEqual(curve, [(0, 1), (1, .75), (2, .5), (3, .25), (4, 0)])

    def test_edges(self):
        self.assertEqual(a.km([]), [(0, 1)])
        self.assertEqual(a.km([(5, False), (9, False)]), [(0, 1)])
        self.assertEqual(a.km([(0, True), (0, True), (5, True), (5, False)]), [(0, .5), (5, .25)])
        self.assertEqual(a.km([(0, True)]), [(0, 0)])
        self.assertEqual(a.time_of(a.km([(0, True), (5, True)]), .5), 0)

    def test_against_the_definition(self):
        rnd = random.Random(3)
        for _ in range(60):
            some = [(rnd.randrange(15), rnd.random() < .6) for _ in range(rnd.randrange(1, 40))]
            curve = a.km(some)
            for t in [x / 2.0 for x in range(32)]:
                self.assertAlmostEqual(a.share_at(curve, t), plain_km(some, t))
            for share in [x / 20.0 for x in range(21)]:
                want = next((t for t in range(15) if plain_km(some, t) <= share + 1e-9), None)
                self.assertEqual(a.time_of(curve, share), want)

    def test_watched_from_some_age_on(self):
        # The one that ends at 6 came into sight at 5, the one that never ends at 4. At 4: 1 of 3. At 6:
        # 1 of 3. At 8: 1 of 2.
        curve = a.km([(4, True), (6, True), (8, True), (9, False)], [5, 4])
        self.assertEqual([(t, round(s, 3)) for t, s in curve], [(0, 1), (4, .667), (6, .444), (8, .222)])
        # One that ends the moment it comes into sight was there.
        self.assertEqual(a.km([(4, True), (9, False)], [4, 4]), [(0, 1), (4, .5)])
        self.assertEqual(a.km([(4, True), (9, False)], [4, 5]), [(0, 1), (4, 0)])
        rnd = random.Random(6)
        for _ in range(60):
            some = [(rnd.randrange(15), rnd.random() < .6) for _ in range(rnd.randrange(1, 40))]
            entered = [rnd.randrange(s + 1) if rnd.random() < .5 else 0 for s, _ in some]
            curve = a.km(some, [e for e in entered if e])
            for t in range(16):
                self.assertAlmostEqual(a.share_at(curve, t), plain_km(some, t, entered))

    def test_what_is_unfinished_counts(self):
        # Waits of 60 minutes on average, asked for at any time of the last three hours. Half of all
        # requests start within 60 * ln 2 = 41.6 minutes. Those that did start say much less.
        rnd = random.Random(8)
        runs = []
        for i in range(4000):
            created = -rnd.uniform(0, 180)
            started = created + rnd.expovariate(1 / 60.0)
            runs.append(run("r%d" % i, created, started if started <= 0 else None))
        model = a.wait_model(runs, NOW, NOW - DAY, A, 1)
        self.assertAlmostEqual(a.time_of(model.curve, .5) / MIN, 41.6, delta=3)
        only_started = percentile([(r.started - r.created) / MIN for r in runs if r.started is not None], 50)
        self.assertLess(only_started, 34)


class SurvivalTests(unittest.TestCase):
    def test_by_hand(self):
        runs = [run("a", -500, -400, -390),                        # taken back after 10 minutes
                run("b", -500, -400, -370, phase="succeeded"),     # finished after 30: not taken back before that
                run("c", -500, -400, -340),                        # taken back after 60
                run("d", -500, -100)]                              # running for 100 minutes
        s = a.survival(runs, NOW, NOW - DAY)
        # 3 of 4 at 10 minutes; then one of the two still watched at 60.
        self.assertEqual((s["n"], s["events"], s["s5"], s["s30"], s["s60"], s["s240"]), (4, 2, 1, .75, .375, None))
        # The third figure: how many were still being watched at that age, and could have been seen taken back.
        self.assertEqual((s["median_min"], s["curve"]),
                         (60, [[0, 1, 4], [10, .75, 4], [30, .75, 3], [60, .375, 2], [100, .375, 1]]))

    def test_who_counts(self):
        runs = [run("a", -500, -400, -390), run("r", -500, -400, -390, quota="RESERVED"),
                run("dbg", -500, -400, -390, cluster=DEBUG), run("b", -500, -400, cluster=B), run("q", -10),
                run("old", -9000, -8000, -20)]
        self.assertEqual(a.survival(runs, NOW, NOW - DAY)["n"], 2)
        self.assertEqual(a.survival(runs, NOW, NOW - DAY, A)["n"], 1)
        self.assertEqual(a.survival(runs, NOW, NOW - 400 * MIN, A)["n"], 1)
        self.assertEqual(a.survival(runs, NOW, NOW - 399 * MIN, A)["n"], 0)
        # Seen from 395 minutes ago nothing has been taken back yet.
        self.assertEqual(a.survival(runs, NOW - 395 * MIN, NOW - DAY, A)["events"], 0)

    def test_nothing_known(self):
        nothing = dict.fromkeys(("s5", "s30", "s60", "s240", "median_min"), None)
        nothing.update(n=0, events=0, curve=[])
        self.assertEqual(a.survival([], NOW, 0), dict(nothing, tail_min=None))
        self.assertEqual(a.survival([], NOW, NOW - DAY, A, 0), dict(nothing, tail_min=0))
        # All of them gone after seven minutes: what holds for half an hour is known, nothing is left by then.
        s = a.survival([run("a", -90, -80, -73), run("b", -90, -80, -73)], NOW, 0)
        self.assertEqual((s["s5"], s["s30"], s["s240"], s["median_min"]), (1, 0, 0, 7))
        # Lasted no time: the end is before the start.
        s = a.survival([run("a", -90, -80, -85)], NOW, 0)
        self.assertEqual((s["n"], s["events"], s["s5"], s["curve"]), (1, 1, 0, [[0, 0, 1]]))

    def test_against_the_definition(self):
        for seed in range(12):
            runs = random_runs(seed, n=200)
            for now in (NOW, NOW - DAY):
                some = [(min(end_of(r), now) - r.started, taken_back(r) and end_of(r) <= now) for r in runs
                        if r.quota == "SPOT" and r.cluster != DEBUG and r.started is not None
                        and now - 2 * DAY <= r.started <= now]
                s = a.survival(runs, now, now - 2 * DAY)
                self.assertEqual((s["n"], s["events"]), (len(some), sum(e for _, e in some)))
                for k, minutes in (("s5", 5), ("s30", 30), ("s60", 60), ("s240", 240)):
                    self.assertAlmostEqual(s[k], plain_km(some, minutes * 60), delta=.00006)
                # The curve that is drawn is never further from the real one than a step that is left out.
                for t, share, watched in s["curve"]:
                    self.assertAlmostEqual(share, plain_km(some, t * 60), delta=a.CURVE_STEP)
                    self.assertEqual(watched, sum(1 for seconds, _ in some if seconds >= t * 60), (seed, t))
                self.assertEqual(s["curve"][-1][0] * 60, max(seconds for seconds, _ in some))

    def test_the_curve_is_short(self):
        rnd = random.Random(5)
        runs = [run("r%d" % i, -2000, -1900, -1900 + rnd.randrange(1, 1800)) for i in range(3000)]
        curve = a.survival(runs, NOW, 0)["curve"]
        # A step for each part of the share that can be seen, and one for each tenth of those that are watched.
        self.assertLessEqual(len(curve), 1 / a.CURVE_STEP + 10 + math.log(3000) / math.log(10 / 9.0))
        self.assertEqual(sorted(curve, key=lambda p: (p[0], -p[1])), curve)
        self.assertEqual(curve[-1][1], 0)
        # Nobody is taken back, and yet the page can see where fewer than ten are left: no more than a tenth of them
        # goes out of sight between two points.
        lengths = rnd.sample(range(1, 1800), 900)
        finished = [run("f%d" % i, -2000, -1900, -1900 + m, phase="succeeded") for i, m in enumerate(lengths)]
        watched = [n for _, _, n in a.survival(finished, NOW, 0)["curve"]]
        self.assertTrue(all(y >= x - max(1, x // 10) for x, y in zip(watched, watched[1:])), watched)
        self.assertEqual((watched[0], watched[-1]), (900, 1))

    def test_the_tail_comes_from_more_days(self):
        # Yesterday five were taken back after ten minutes, and twenty finished after an hour.
        runs = [run("t%d" % i, -1500, -1440, -1430) for i in range(5)]
        runs += [run("f%d" % i, -1500, -1440, -1380, phase="succeeded") for i in range(20)]
        # Ten days ago ten were taken back after five hours, ten after ten.
        old = [run("o%d-%d" % (h, i), -14500, -14400, -14400 + 60 * h) for h in (5, 10) for i in range(10)]
        since = NOW - 2 * DAY
        alone = a.survival(runs + old, NOW, since)
        self.assertEqual(alone["curve"], [[0, 1, 25], [10, .8, 25], [60, .8, 20]])
        self.assertEqual((alone["s60"], alone["s240"], alone["tail_min"]), (.8, None, None))
        s = a.survival(runs + old, NOW, since, None, NOW - 14 * DAY)
        # Of those that were watched for five hours half were taken back then: what is left goes on from .8.
        self.assertEqual(s["curve"], [[0, 1, 25], [10, .8, 25], [60, .8, 20], [300, .4, 20], [600, 0, 10]])
        self.assertEqual((s["n"], s["events"], s["s240"], s["median_min"], s["tail_min"]), (25, 5, .8, 300, 60))
        # With fewer than twenty it says nothing by itself: all of it is that of the two weeks.
        few = a.survival(runs[:19] + old, NOW, since, None, NOW - 14 * DAY)
        self.assertEqual((few["n"], few["tail_min"]), (19, 0))
        self.assertEqual(few["curve"], a.survival(runs[:19] + old, NOW, NOW - 14 * DAY)["curve"])
        # None in these days: the curve is still there.
        none = a.survival(old, NOW, since, None, NOW - 14 * DAY)
        self.assertEqual((none["n"], none["events"], none["s60"], none["median_min"]), (0, 0, 1, 300))
        # What is asked for goes back further than that, or just as far.
        for days in (14, 20):
            every = a.survival(runs + old, NOW, NOW - days * DAY, None, NOW - 14 * DAY)
            self.assertEqual((every["n"], every["tail_min"]), (45, None))

    def test_a_joined_curve_falls(self):
        for seed in range(20):
            runs = random_runs(seed, n=400, days=14)
            for hours in (6, 24, 72):
                since, before = NOW - hours * HOUR, NOW - 14 * DAY
                s, own = a.survival(runs, NOW, since, B, before), a._lives(runs, NOW, since, B)
                times, shares, watched = zip(*s["curve"])
                self.assertEqual((list(times), list(shares)), (sorted(times), sorted(shares, reverse=True)), seed)
                self.assertEqual(times[-1] * 60, max(seconds for seconds, _ in a._lives(runs, NOW, before, B)))
                self.assertEqual((s["n"], s["events"]), (len(own), sum(event for _, event in own)))
                # As far as twenty of its own were watched it is its own.
                for t, share, n in s["curve"]:
                    if n == sum(1 for seconds, _ in own if seconds >= t * 60) >= 20:
                        self.assertAlmostEqual(share, plain_km(own, t * 60), delta=.0001)


class FirstDayTests(unittest.TestCase):
    def hours(self, waits, lives):
        """Both in minutes: ``(how long, whether it started)`` and ``(how long, whether it was taken back)``."""
        waits = [(m * MIN, started) for m, started in waits]
        model = a.WaitModel(a.km(waits), sorted(seconds for seconds, _ in waits), len(waits), 1)
        return a.first_day(model, [(m * MIN, taken) for m, taken in lives])

    def test_by_hand(self):
        kept = [(100, False)] * 3  # nobody has ever been taken back
        self.assertEqual(self.hours([(0, True)] * 3, kept), 24)
        self.assertEqual(self.hours([(60, True)] * 3, kept), 23)
        # Two start at once, and two are still waiting. The usual wait is nothing, yet that is not a whole day.
        self.assertEqual(self.hours([(0, True)] * 2 + [(180, False)] * 2, kept), 12)
        # What starts after a day does not work in it.
        self.assertEqual(self.hours([(0, True), (1440, True), (1500, True), (3000, True)], kept), 6)
        self.assertEqual(self.hours([(1500, True)] * 3, kept), 0)
        # Everything is taken back after two hours, or cut off by the end of the day.
        self.assertAlmostEqual(self.hours([(0, True), (1410, True), (1410, True)], [(120, True)] * 3), (2 + .5 + .5) / 3)

    def test_beyond_what_was_watched(self):
        # Half are gone after an hour, the others were watched for two: two were taken back in six hours of work, so
        # the half that is left goes at one in three hours.
        got = self.hours([(0, True)] * 3, [(60, True)] * 2 + [(120, False)] * 2)
        self.assertAlmostEqual(got, 1 + .5 + .5 * 3 * (1 - math.exp(-22 / 3.0)))

    def test_against_every_pair(self):
        # Where the end of all was seen, any wait may meet any life.
        rnd = random.Random(3)
        for _ in range(20):
            waits = [rnd.choice((0, rnd.randrange(90), rnd.randrange(2000))) for _ in range(rnd.randrange(3, 40))]
            lives = [rnd.choice((0, rnd.randrange(60), rnd.randrange(3000))) for _ in range(rnd.randrange(3, 40))]
            want = sum(min(life, max(0, 1440 - wait)) for wait in waits for life in lives)
            self.assertAlmostEqual(self.hours([(w, True) for w in waits], [(x, True) for x in lives]),
                                   want / 60.0 / len(waits) / len(lives))

    def test_too_little_is_known(self):
        some, kept = [(10, True)] * 3, [(100, False)] * 3
        self.assertIsNone(self.hours(some[:2], kept))
        self.assertIsNone(self.hours(some, kept[:2]))
        # Nobody has been watched for an hour. When nobody lasts for one, that is known.
        self.assertIsNone(self.hours(some, [(59, False)] * 3))
        self.assertIsNone(self.hours(some, [(10, True)] * 5 + [(59, False)]))
        self.assertAlmostEqual(self.hours(some, [(10, True)] * 3), 1 / 6.0)


class WaitTests(unittest.TestCase):
    def test_a_request_that_has_waited(self):
        # Waits of 10, 20, ... 100 minutes, all over.
        runs = [run("r%d" % i, -900, -900 + 10 * i) for i in range(1, 11)]
        model = a.wait_model(runs, NOW, NOW - DAY, A, 1)
        self.assertEqual(a.eta(model, 0), {"p20": 20, "p50": 50, "p80": 80, "n": 10})
        # Half an hour in, seven are left: 40 ... 100. After 40 five sevenths are, after 70 three.
        self.assertEqual(a.eta(model, 30 * MIN), {"p20": 20, "p50": 40, "p80": 60, "n": 10})
        # Two requests that waited longer than 80 minutes say nothing.
        self.assertEqual(a.eta(model, 70 * MIN), {"p20": 10, "p50": 20, "p80": 30, "n": 10})
        self.assertEqual(a.eta(model, 80 * MIN), {"p20": None, "p50": None, "p80": None, "n": 10})
        self.assertEqual(a.eta(model, -5), a.eta(model, 0))

    def test_as_the_waits_that_were_longer(self):
        rnd = random.Random(4)
        for _ in range(40):
            some = [60 * rnd.randrange(1, 200) for _ in range(rnd.randrange(5, 60))]
            model = a.wait_model([run("r%d" % i, -900, -900 + s / 60) for i, s in enumerate(some)], NOW, 0, A, 1)
            waited = 60 * rnd.randrange(0, 150)
            left = sorted(s for s in some if s > waited or not waited)
            got = a.eta(model, waited)
            if len(left) < 3:
                self.assertEqual((got["p20"], got["p50"], got["p80"]), (None, None, None))
                continue
            for k, p in (("p20", .2), ("p50", .5), ("p80", .8)):
                want = left[int(math.ceil(p * len(left) - 1e-9)) - 1]
                self.assertAlmostEqual(got[k], (want - waited) / 60)

    def test_where_the_curve_does_not_reach(self):
        # Two of eight started, six still wait: half of them have not started yet.
        runs = [run("s%d" % i, -300, -290) for i in range(2)] + [run("q%d" % i, -300) for i in range(6)]
        self.assertEqual(a.eta(a.wait_model(runs, NOW, 0, A, 1), 0), {"p20": 10, "p50": None, "p80": None, "n": 8})

    def test_who_is_asked(self):
        ones = [run("o%d" % i, -500, -490) for i in range(19)]
        fours = [run("f%d" % i, -500, -400, gpus=4) for i in range(5)]
        others = [run("b", -500, -499, cluster=B), run("std", -500, -499, quota="RESERVED"),
                  run("old", -1500, -1400), run("none", None, -499)]
        since = NOW - 1000 * MIN
        # 19 of the same size are too few: all sizes. 20 are enough.
        self.assertEqual(a.wait_model(ones + fours + others, NOW, since, A, 1).n, 24)
        self.assertEqual(a.wait_model(ones + fours + others + [run("o", -500, -490)], NOW, since, A, 1).n, 20)
        # With the standard one there are 20 of them.
        self.assertEqual(a.wait_model(ones + fours + others, NOW, since, A, 1, None).n, 20)
        self.assertEqual(a.wait_model(ones + fours[:2] + others, NOW, since, A, 4, None).n, 22)
        self.assertEqual(a.wait_model(ones + fours + others, NOW, since, A, 1, "RESERVED").n, 1)
        # Seen from the past, a request that was made later is not there yet and one that started later still waits.
        model = a.wait_model(ones + fours, NOW - 450 * MIN, since, A, 4)
        self.assertEqual((model.n, a.time_of(model.curve, .1)), (5, None))
        self.assertEqual(a.wait_model(ones + fours, NOW - 501 * MIN, since, A, 4).n, 0)
        # The first moment of the time asked about belongs to it.
        self.assertEqual(a.wait_model(fours, NOW, NOW - 500 * MIN, A, 4).n, 5)
        self.assertEqual(a.wait_model(fours, NOW, NOW - 500 * MIN + 1, A, 4).n, 0)

    def test_a_large_request_among_small_ones(self):
        """It waits as long as the other large ones, few as they are, and not like the many for a single GPU."""
        ones = [run("o%d" % i, -900, -895) for i in range(60)]
        large = [run("l%d" % i, -900, -900 + 60 * i, gpus=g) for i, g in enumerate((2, 4, 8, 4, 2), 1)]
        model = a.wait_model(ones + large, NOW, 0, A, 4)
        self.assertEqual((model.sizes, a.eta(model, 0)), ((2, 8), {"p20": 60, "p50": 180, "p80": 240, "n": 5}))
        # Half as many GPUs at least: for eight there are the three with four and more.
        self.assertEqual([a.wait_model(ones + large, NOW, 0, A, g).sizes for g in (8, 9, 1)], [(4, 8), (1, 8), (1, 1)])
        self.assertEqual(a.wait_model([], NOW, 0, A, 1).sizes, (0, 0))

    def test_a_start_before_the_request(self):
        model = a.wait_model([run("r%d" % i, -300, -310) for i in range(3)], NOW, 0, A, 1)
        self.assertEqual((model.seconds, a.eta(model, 0)), ([0, 0, 0], {"p20": 0, "p50": 0, "p80": 0, "n": 3}))

    def test_given_up_is_not_started(self):
        runs = [run("g%d" % i, -300, None, -200, phase="stopped") for i in range(9)] + [run("s", -300, -290)]
        self.assertEqual(a.eta(a.wait_model(runs, NOW, 0, A, 1), 0), {"p20": None, "p50": None, "p80": None, "n": 10})

    def test_by_hour(self):
        noon = local(2026, 12, 7, 12)

        def at(hour, wait, n, day=0):
            base = (noon + day * DAY + (hour - 12) * HOUR - NOW) / MIN
            return [run("h%d-%d-%d-%d" % (hour, day, wait, i), base + 1, base + 1 + wait) for i in range(n)]
        rows = a.wait_by_hour(at(3, 10, 12) + at(3, 30, 11, -1) + at(9, 5, 1), noon + 6 * HOUR, noon - 3 * DAY, A)
        self.assertEqual([r[0] for r in rows], list(range(24)))
        self.assertEqual((rows[3], rows[9], rows[4]), ([3, 10, 23], [9, 5, 1], [4, None, 0]))
        with zone(SHANGHAI):
            # Half past seven in the evening there.
            made = (local(2026, 12, 7, 19, 30) - NOW) / MIN
            rows = a.wait_by_hour([run("x", made, made + 4)], local(2026, 12, 8), NOW - 9 * DAY, A)
            self.assertEqual([r[0] for r in rows if r[2]], [19])

    def test_by_hour_for_larger_ones(self):
        three = (local(2026, 12, 7, 3) - NOW) / MIN
        runs = [run("t%d" % i, three - i * 1440, three - i * 1440 + 10 * (i + 1), gpus=2) for i in range(3)]
        runs += [run("u%d" % i, three + 60 + i, three + 61 + i, gpus=2) for i in range(20)]
        runs += [run("e%d" % i, three, three + 9, gpus=8) for i in range(24)]
        runs += [run("one", three, three + 1), run("r", three, three + 1, gpus=2, quota="RESERVED")]
        spot = a.spot_answer(runs, grouper(), NOW, 336, ME)["clusters"][0]
        # 23 for two cards say too little about the hours of a day, and for four there is none.
        self.assertEqual((sorted(spot["wait_by_hour_of"]), spot["wait_by_hour_of"]["2"], spot["wait_by_hour_of"]["4"]),
                         (["2", "4", "8"], None, None))
        self.assertEqual(spot["wait_by_hour_of"]["8"], [[h, 9 if h == 3 else None, 24 * (h == 3)] for h in range(24)])
        more = run("m", three + 30, three + 30 + 40, gpus=2)
        rows = a.spot_answer(runs + [more], grouper(), NOW, 336, ME)["clusters"][0]["wait_by_hour_of"]["2"]
        self.assertEqual((rows[3], rows[4], rows[5]), ([3, 20, 4], [4, 1, 20], [5, None, 0]))
        # Only those of the time that the page shows.
        self.assertIsNone(a.spot_answer(runs + [more], grouper(), NOW, 24, ME)["clusters"][0]["wait_by_hour_of"]["2"])
        # On a debug cluster both kinds stand in one line, as for one card.
        debug = [x._replace(cluster=DEBUG) for x in runs]
        self.assertEqual(a.spot_answer(debug, grouper(), NOW, 336, ME)["clusters"][0]["wait_by_hour_of"]["2"][3], [3, 10, 4])


class MovingTests(unittest.TestCase):
    """The wait in a queue that goes on as in the last three hours."""

    def test_by_hand(self):
        runs = [run("a", -200, -100),   # was 20 minutes old when the three hours began, started at 100
                run("b", -150, -120),   # started at 30
                run("c", -250),         # was 70 minutes old, still waits
                run("d", -40),          # still waits
                run("e", -400, -181)]   # started before
        # At 30 minutes one of a, b and d is started, at 100 one of a and c.
        self.assertEqual(a._moving(runs, NOW), (2, 100, 250))
        # With three more like c it is one of five: more than half wait for longer than anybody has.
        self.assertEqual(a._moving(runs + [run("c%d" % i, -250) for i in range(2)], NOW), (2, 100, 250))
        self.assertEqual(a._moving(runs + [run("c%d" % i, -250) for i in range(3)], NOW), (2, None, 250))
        # As it was 110 minutes ago: at 30 one of a, b and c, then e, the only one that was in sight at 219.
        self.assertEqual(a._moving(runs, NOW - 110 * MIN), (2, 219, 219))
        self.assertEqual(a._moving([], NOW), (0, None, 0))

    def test_the_edge_of_the_three_hours(self):
        self.assertEqual(a._moving([run("x", -300, -180)], NOW), (1, 120, 120))
        self.assertEqual(a._moving([run("x", -300, -180.1)], NOW), (0, None, 0))
        # Given up counts as long as it stood there, and is no start.
        self.assertEqual(a._moving([run("x", -300, None, -100, phase="stopped")], NOW), (0, None, 200))
        self.assertEqual(a._moving([run("x", -300, None, -181, phase="stopped")], NOW), (0, None, 0))

    def test_who_counts(self):
        some = [run("g", -90, -80, gpus=2), run("r", -90, -80, quota="RESERVED"), run("n", None, -80)]
        self.assertEqual(a._moving(some, NOW), (0, None, 0))
        self.assertEqual(a._moving([run("late", -5, -1)], NOW - 6 * MIN), (0, None, 0))
        # A start before the request is a wait of no time.
        self.assertEqual(a._moving([run("odd", -90, -100)], NOW), (1, 0, 0))

    def test_against_the_definition(self):
        reached = 0
        for seed in range(12):
            runs = random_runs(seed, n=1200)
            for now in (NOW, NOW - DAY, NOW - 100 * MIN):
                since, there = now - 3 * HOUR, []
                for r in runs:
                    if (r.cluster, r.gpus, r.quota) == (B, 1, "SPOT") and r.created is not None and r.created <= now:
                        left = max(r.created, end_of(r) if r.started is None else r.started)
                        there.append((r.created, min(left, now), r.started is not None and left <= now))
                there = [x for x in there if x[1] >= since]
                # Minute by minute: who was of this age in these hours, and who was started at it.
                share, median, starts = 1.0, None, 0
                for age in range(0, 72 * 60):
                    here = [x for x in there if since <= x[0] + age * MIN <= x[1]]
                    gone = sum(1 for x in here if x[2] and x[0] + age * MIN == x[1])
                    starts += gone
                    share *= 1 - gone / float(len(here)) if gone else 1
                    if median is None and share <= .5 + 1e-9:
                        median = age
                longest = max((x[1] - x[0]) / MIN for x in there)
                self.assertEqual(a._moving([r for r in runs if r.cluster == B], now), (starts, median, longest), seed)
                reached += median is not None
        self.assertGreater(reached, 9)

    def test_a_queue_that_has_slowed_down(self):
        # Until three hours ago a request waited for an hour on average, since then the queue moves at a
        # quarter of that pace: half of the requests now wait for 240 * ln 2 = 166 minutes. By the waits
        # of those that were started in these hours it would be much less.
        rnd, runs = random.Random(11), []
        for i in range(12000):
            created = -rnd.uniform(0, 720)
            started = created + rnd.expovariate(1 / 60.0)
            if started > -180:
                started = max(created, -180) + rnd.expovariate(1 / 240.0)
            runs.append(run("r%d" % i, created, started if started <= 0 else None))
        self.assertAlmostEqual(a._moving(runs, NOW)[1], 166.4, delta=10)
        lately = [(r.started - r.created) / MIN for r in runs if r.started is not None and r.started >= NOW - 3 * HOUR]
        self.assertLess(percentile(lately, 50), 100)


class HourlyTests(unittest.TestCase):
    now = local(2026, 12, 7, 15, 30)

    def test_edges_of_an_hour(self):
        three = (local(2026, 12, 7, 15) - NOW) / MIN
        runs = [run("x", three - 9, three, three + 10), run("z", three - 9, three + 29, three + 33),
                run("y", three - 9, three - 1 / 60.0, three + 6, user=YOU, gpus=2)]
        rows = a.hourly(runs, self.now, 2, A, ME)
        # y started one second before three o'clock and was taken back after it; z has run for one minute.
        self.assertEqual(rows, [[local(2026, 12, 7, 14), 2, 2, 0, 0, 0, None, 2],
                                [local(2026, 12, 7, 15), 2, 1, 3, 2, 1, None, 0]])

    def test_what_was_asked_for_in_an_hour(self):
        """The wait belongs to the hour of the request, whenever it was started."""
        two = (local(2026, 12, 7, 14) - NOW) / MIN

        def hours(*runs):
            return [r[6:] for r in a.hourly([x for some in runs for x in some], self.now, 2, A, ME)]
        some = [run("a%d" % i, two + i, two + i + 30 * i, user=YOU) for i in range(1, 4)]
        self.assertEqual(hours(some), [[60, 3], [None, 0]])
        self.assertEqual(hours(some[:2]), [[None, 2], [None, 0]])
        # One that still waits counts with its wait so far, and one that was given up until then.
        self.assertEqual(hours(some, [run("q", two + 9)]), [[60, 4], [None, 0]])
        self.assertEqual(hours(some, [run("g", two, None, two + 5, phase="stopped")]), [[60, 4], [None, 0]])
        # When they are what the median rests on it is not known yet.
        self.assertEqual(hours(some, [run("q%d" % i, two + 5) for i in range(4)]), [[None, 7], [None, 0]])
        # Other sizes and the standard card have lines of their own, but not on a debug cluster.
        other = [run("b", two + 1, two + 2, gpus=2), run("s", two + 1, two + 2, quota="RESERVED")]
        self.assertEqual(hours(some, other), [[60, 3], [None, 0]])
        debug = [x._replace(cluster=DEBUG) for x in some + other]
        self.assertEqual(a.hourly(debug, self.now, 2, DEBUG)[0][6:], [30, 4])

    def test_five_minutes(self):
        three = (local(2026, 12, 7, 15) - NOW) / MIN
        for minutes, kept in ((4.99, 0), (5, 1)):
            row = a.hourly([run("x", three, three + 1, three + 1 + minutes)], self.now, 1, A)[0]
            self.assertEqual(row[1:4], [1, kept, 1])

    def test_against_the_definition(self):
        for seed in range(12):
            runs = random_runs(seed, n=200)
            for now, hours in ((NOW, 72), (NOW - 100 * MIN, 5), (NOW - 25 * HOUR, 1)):
                for c in (A, B, DEBUG):
                    traffic = [r for r in runs if r.cluster == c and r.started is not None and r.started <= now
                               and (c == DEBUG or r.quota == "SPOT")]
                    rows = a.hourly(runs, now, hours, c, ME)
                    self.assertEqual(len(rows), hours)
                    self.assertEqual({y[0] - x[0] for x, y in zip(rows, rows[1:])} or {3600}, {3600})
                    self.assertTrue(rows[-1][0] <= now < rows[-1][0] + 3600)
                    for t, *got in rows:
                        began = [r for r in traffic if t <= r.started < t + 3600]
                        gone = [r for r in traffic if taken_back(r) and t <= end_of(r) < t + 3600
                                and end_of(r) <= now]
                        want = [sum(r.gpus for r in some) for some in (
                            began, [r for r in began if min(end_of(r), now) - r.started >= 300], gone,
                            [r for r in began if r.user == ME], [r for r in gone if r.user == ME])]
                        asked = [r for r in runs if (r.cluster, r.gpus) == (c, 1) and (c == DEBUG or r.quota == "SPOT")
                                 and r.created is not None and t <= r.created < t + 3600 and r.created <= now]
                        self.assertEqual(got[:5] + got[6:], want + [len(asked)], (seed, c, t))


class SpotTests(unittest.TestCase):
    def answer(self, runs, hours=72, now=NOW):
        return a.spot_answer(runs, grouper(runs), now, hours, ME)

    def cluster(self, runs, name=A, **kw):
        return next(c for c in self.answer(runs, **kw)["clusters"] if c["name"] == name)

    def started(self, ago, wait, n=1, **kw):
        """``n`` runs still running that started ``ago`` minutes ago after waiting ``wait`` minutes."""
        return [run("s%s-%s-%d" % (ago, wait, i), -ago - wait, -ago, **kw) for i in range(n)]

    def test_shape(self):
        runs = [run("a1", -90, -80), run("a2", -90, -80, -60, user=YOU, gpus=2), run("q", -20, gpus=4),
                run("q2", -20, gpus=2, user=YOU), run("b", -90, -80, cluster=B),
                run("d", -90, -80, cluster=DEBUG, quota="RESERVED"), run("nowhere", -90, -80, cluster="")]
        out = self.answer(runs)
        self.assertEqual(set(out), {"hours", "now", "clusters", "waves", "submit"})
        self.assertEqual([c["name"] for c in out["clusters"]], [A, B, DEBUG])
        self.assertEqual(pick(out["clusters"], "display_name", "kind", "running_gpus", "mine_gpus", "queued_gpus",
                              "mine_queued_gpus")[0], ("gpu_cluster_a", "computing", 1, 1, 6, 4))
        c = out["clusters"][0]
        self.assertEqual(c["last_3h"], {"starts": 3, "survived": 3, "short": 0, "fresh": 0, "reclaimed": 2,
                                        "kept_per_h": 1})
        self.assertEqual((len(c["hourly"]), len(c["wait_by_hour"])), (72, 24))
        self.assertTrue({"wait", "waits", "wait_by_hour_of", "peak", "survival", "mood", "mood_text", "rhythm",
                         "standard"} <= set(c))
        debug = out["clusters"][2]
        self.assertEqual((debug["kind"], debug["last_3h"]["starts"], debug["first_day_h"]), ("debug", 1, None))
        self.assertTrue({"wait", "waits", "wait_by_hour_of", "peak"} <= set(debug))
        self.assertFalse({"survival", "mood", "mood_text", "rhythm", "standard"} & set(debug))

    def test_what_is_needed(self):
        # The waves of two weeks, also when the page shows three days, and the first one of a window has a beginning.
        self.assertEqual((a.spot_since(NOW, 72), a.spot_since(NOW, 400)),
                         (a.waves_since(NOW - 14 * DAY), a.waves_since(NOW - 400 * HOUR)))

    def test_with_what_is_needed_it_is_the_same(self):
        """The runs since spot_since() say as much as all there are."""
        for seed in range(6):
            runs = random_runs(seed, n=1500, days=30)
            for hours in (1, 72, 400):
                lately = [r for r in runs if end_of(r) >= a.spot_since(NOW, hours)]
                self.assertLess(len(lately), len(runs))
                got, want = (a.spot_answer(some, grouper(runs), NOW, hours, ME, NOW - 40 * DAY)
                             for some in (lately, runs))
                self.assertEqual(got, want, (seed, hours))

    def test_the_last_three_hours(self):
        runs = [run("in", -200, -180, -176), run("out", -200, -180.1), run("late", -400, -300, -180),
                run("early", -400, -300, -181), run("new", -9, -4)]
        # One was gone after four minutes, the other is four minutes old: only the first is a bad sign.
        self.assertEqual(a._lately(runs, NOW, A), {"starts": 2, "survived": 0, "short": 1, "fresh": 1, "reclaimed": 2,
                                                   "kept_per_h": 0})
        c = a._lately(runs + [run("big", -90, -80, gpus=4), run("done", -60, -50, -46, gpus=2, phase="succeeded")], NOW, A)
        self.assertEqual((c["starts"], c["survived"] + c["short"] + c["fresh"], c["short"]), (8, 8, 3))

    def waits(self, n, started, *minutes):
        return dict(zip(("p20", "p50", "p80", "p90", "max"), minutes or [None] * 5), n=n, started=started)

    def test_waits(self):
        runs = [run("r%d" % i, -900, -900 + 10 * i) for i in range(1, 21)] + [run("big", -900, -100, gpus=8)]
        self.assertEqual(self.cluster(runs)["wait"], self.waits(20, 20, 40, 100, 160, 180, 200))
        self.assertEqual(self.cluster(runs[:3])["wait"], self.waits(3, 3, 10, 20, 30, 30, 30))
        # Two are too few to say anything, but it is said that there were two. Large ones say nothing about one card.
        self.assertEqual(self.cluster(runs[:2] + runs[20:])["wait"], self.waits(2, 2))
        # Asked for before the window.
        self.assertEqual(self.cluster(runs, hours=14)["wait"], self.waits(0, 0))
        # Those that still wait, and one that was given up: three of six were started, the last after half an hour.
        # Nobody has waited for longer than those that still do.
        some = runs[:3] + [run("q%d" % i, -100) for i in range(2)] + [run("g", -200, None, -150, phase="stopped")]
        self.assertEqual(self.cluster(some)["wait"], self.waits(6, 3, 20, 30, None, None, 100))

    def test_waits_by_the_number_of_cards(self):
        runs = [run("r%d" % i, -900, -900 + 10 * i) for i in range(1, 21)]
        runs += [run("t%d" % i, -900, -900 + 30 * i, gpus=2) for i in range(1, 4)] + [run("t", -900, gpus=2)]
        runs += [run("f%d" % i, -900, -800, gpus=4) for i in range(2)]
        runs += [run("r", -900, -899, gpus=8, quota="RESERVED"), run("three", -900, -899, gpus=3)]
        c = self.cluster(runs)
        # Only requests for just as many cards count, and every size has a row.
        self.assertEqual(c["waits"], [dict(self.waits(20, 20, 40, 100, 160, 180, 200), gpus=1),
                                      dict(self.waits(4, 3, 30, 60, None, None, 900), gpus=2),
                                      dict(self.waits(2, 2), gpus=4), dict(self.waits(0, 0), gpus=8)])
        for hours in (1, 14, 72, 336):  # always those of three days, whatever the page shows
            self.assertEqual(self.cluster(runs, hours=hours)["waits"], c["waits"], hours)
        old = [run("o%d" % i, -73 * 60, -4000, gpus=8) for i in range(9)]
        self.assertEqual(self.cluster(runs + old, hours=336)["waits"], c["waits"])
        # The wait of the 72 hours is the row for one card.
        self.assertEqual(dict(c["wait"], gpus=1), c["waits"][0])
        # On a debug cluster every request stands in the same line.
        debug = [r._replace(cluster=DEBUG) for r in runs]
        self.assertEqual(self.cluster(debug, DEBUG)["waits"][3], dict(self.waits(1, 1), gpus=8))
        both = [run("b%d" % i, -900, -900 + 10 * i, cluster=DEBUG, quota=("SPOT", "RESERVED")[i % 2]) for i in range(1, 6)]
        self.assertEqual(self.cluster(both, DEBUG)["waits"][0], dict(self.waits(5, 5, 10, 30, 40, 50, 50), gpus=1))

    def test_waits_for_the_standard_card(self):
        """It has a line of its own: one waits there until it is given back."""
        def some(n, **kw):
            return [run("s%d" % i, -900, -900 + 10 * i, quota="RESERVED", **kw) for i in range(1, n + 1)]
        spot = self.started(1000, 5, 9)
        self.assertEqual(self.cluster(spot + some(5))["standard"], {"n": 5, "p50": 30, "p80": 40})
        self.assertEqual(self.cluster(spot + some(3))["standard"], {"n": 3, "p50": 20, "p80": 30})
        self.assertIsNone(self.cluster(spot + some(2))["standard"])
        self.assertIsNone(self.cluster(spot + some(5, gpus=2))["standard"])
        # Those that still wait count as such: half of the six were started, and more nobody knows.
        waiting = [run("q%d" % i, -800, quota="RESERVED") for i in range(3)]
        self.assertEqual(self.cluster(spot + some(3) + waiting)["standard"], {"n": 6, "p50": 30, "p80": None})
        # Always those of three days, as in ``waits``.
        old = [run("o%d" % i, -73 * 60, -4000, quota="RESERVED") for i in range(9)]
        for hours in (1, 72, 336):
            self.assertEqual(self.cluster(spot + some(5) + old, hours=hours)["standard"]["n"], 5, hours)

    def test_waits_are_not_corrected(self):
        """For three hours nothing has moved: the forecast says so, and this what the three days were like."""
        runs = self.started(1000, 100, 20) + [run("q%d" % i, -170) for i in range(9)]
        c, whatif = self.cluster(runs), a.forecast_answer(runs, grouper(runs), NOW, ME)["whatif"]
        self.assertEqual((c["waits"][0]["p50"], whatif[0]["p50"]), (100, None))

    def test_one_usual_wait_everywhere(self):
        """The one of the notices and of the advice is the wait that the page 抢卡 shows of its three days."""
        for seed in range(8):
            runs = random_runs(seed, n=600, days=6)
            for hours in (1, 24, 336):
                for c in self.answer(runs, hours=hours)["clusters"]:
                    if c["kind"] == "computing":
                        self.assertEqual(c["wait_now"]["usual_p50"], c["waits"][0]["p50"])
                        self.assertIsNotNone(c["wait_now"]["usual_p50"])

    def test_the_most_cards_at_once(self):
        two = [run("x", -400, -300, -100, gpus=2), run("y", -400, -200, -50, gpus=3, user=YOU, phase="succeeded"),
               run("z", -400, -100, gpus=2, quota="RESERVED"), run("q", -400, gpus=64)]
        # Five from 200 minutes ago on; the one that begins as another ends does not make it seven.
        for hours in (1, 72):
            self.assertEqual(self.cluster(two, hours=hours)["peak"], {"gpus": 5, "t": NOW - 200 * 60})
        self.assertEqual(self.cluster([r._replace(cluster=DEBUG) for r in two], DEBUG)["peak"],
                         {"gpus": 5, "t": NOW - 200 * 60})
        # What went on when the two weeks began counts from then on, what was over does not.
        old = [run("o", -30000, -29000, gpus=4), run("gone", -30000, -29000, -15 * 1440, gpus=9)]
        self.assertEqual(self.cluster(two + old)["peak"], {"gpus": 9, "t": NOW - 200 * 60})
        self.assertEqual(self.cluster(old)["peak"], {"gpus": 4, "t": NOW - 14 * 86400})
        # Slices are not cards, and what waits has none.
        for some in ([run("mig", -90, -80, gpus=0)], [run("q", -90)]):
            self.assertIsNone(self.cluster(some)["peak"])

    def test_the_peak_against_every_minute(self):
        for seed in range(6):
            runs = random_runs(seed, n=200)
            for name in (A, B, DEBUG):
                some, levels = [r for r in runs if r.cluster == name], []
                for m in range(4 * 1440, -1, -1):  # the oldest moment first
                    levels.append((sum(r.gpus for r in some if holds(r, NOW - m * MIN)), m))
                most = max(level for level, _ in levels)
                first = next(m for level, m in levels if level == most)
                self.assertEqual(a._peak(some, NOW, NOW - 14 * DAY), {"gpus": most, "t": NOW - first * 60},
                                 (seed, name))

    def lost(self, ago, n=5, **kw):
        """A wave that took ``n`` cards ``ago`` minutes ago, one every second."""
        return [run("l%s-%d" % (ago, i), -ago - 300, -ago - 200, -ago + i / 60.0, **kw) for i in range(n)]

    def rhythm(self, runs, known_from, hours=72):
        return next(c for c in a.spot_answer(runs, grouper(runs), NOW, hours, ME, known_from)["clusters"]
                    if c["name"] == A)["rhythm"]

    def test_how_often_cards_are_taken_back(self):
        # Two within a quarter of an hour are one.
        runs = [r for ago in (18000, 9000, 6000, 5992, 600) for r in self.lost(ago)] + self.lost(300, 7, user=YOU)
        runs += self.lost(200, cluster=B)
        last = {"t": NOW - 300 * 60, "t_end": NOW - 300 * 60 + 6, "gpus": 7, "mine_gpus": 0}
        for hours in (1, 72):  # whatever the page shows
            self.assertEqual(self.rhythm(runs, NOW - 40 * DAY, hours),
                             {"days": 14, "n": 5, "every_h": 14 * 24 / 5.0, "last": last})
        # Since the records began: in four days there were two, which is no rhythm yet.
        self.assertEqual(self.rhythm(runs, NOW - 4 * DAY), {"days": 4, "n": 2, "every_h": None, "last": last})
        self.assertEqual(self.rhythm(runs, NOW - 6000 * MIN), {"days": 4.2, "n": 3, "every_h": 33.3, "last": last})
        self.assertEqual(self.rhythm(runs, NOW - 100 * MIN), {"days": .1, "n": 0, "every_h": None, "last": None})
        # While nobody knows since when all runs are there it is not known how many are missing.
        self.assertIsNone(self.rhythm(runs, None))

    def mood(self, runs):
        return self.cluster(runs)["mood"]

    def test_mood_by_the_waits(self):
        usual, ten = (a._wait_model(self.started(1000, wait, 20), NOW) for wait in (100, 10))
        for wait, mood in ((60, "easy"), (60.1, "normal"), (169.9, "normal"), (170, "hard")):
            self.assertEqual(a._mood([], NOW, None, (3, wait, wait), usual), mood, wait)
        # Ten minutes are quick wherever that is usual.
        self.assertEqual([a._mood([], NOW, None, (3, wait, wait), ten) for wait in (10, 10.1)], ["easy", "normal"])
        # The figures behind it: with many starts these hours count for all, with a handful for half of it at most.
        c = self.cluster(self.started(1000, 100, 200) + self.started(100, 50, 100))
        self.assertEqual((c["wait_now"], c["mood_text"]), ({"n": 100, "p50": 50, "usual_p50": 100}, "好抢"))
        c = self.cluster(self.started(1000, 100, 200) + self.started(100, 50, 3))
        self.assertEqual((c["wait_now"], c["mood_text"]), ({"n": 3, "p50": 70.7, "usual_p50": 100}, "正常"))
        # What is usual is what was so in the last three days.
        for days, p50 in ((2.9, 100), (3.1, None)):
            self.assertEqual(self.cluster(self.started(days * 1440, 100, 9))["wait_now"]["usual_p50"], p50)

    def test_mood_hears_the_requests_that_wait(self):
        usual, lucky = self.started(1000, 100, 200), self.started(50, 5, 30)

        def waiting(n, minutes):
            return [run("q%d" % i, -minutes) for i in range(n)]
        self.assertEqual(self.mood(usual + lucky + waiting(30, 170)), "easy")
        # Thirty of seventy were started after five minutes. How long the others will take nobody knows; it
        # is hard once they have waited for so long that it is in any case.
        for minutes, mood in ((169, "normal"), (170, "hard")):
            c = self.cluster(usual + lucky + waiting(40, minutes))
            self.assertEqual((c["mood"], c["wait_now"]), (mood, {"n": 30, "p50": None, "usual_p50": 100}), minutes)
        # What was made nine hours ago has been started at last, and new requests are started at once: half of it is
        # believed.
        cleared = self.started(60, 540, 100) + self.started(90, 5, 150)
        self.assertEqual(self.cluster(usual + cleared)["wait_now"], {"n": 250, "p50": 52, "usual_p50": 100})

    def test_mood_counts_single_spot_gpus_of_the_last_hours(self):
        usual = self.started(1000, 100, 20)
        for kw in ({"gpus": 2}, {"quota": "RESERVED"}, {"cluster": B}):
            self.assertEqual(self.mood(usual + self.started(100, 5, 3, **kw)), "unknown", kw)
        self.assertEqual(self.mood(usual + self.started(181, 5, 3)), "unknown")
        self.assertEqual(self.mood(usual + self.started(100, 5, 2)), "unknown")

    def test_mood_by_the_oldest_request(self):
        usual = self.started(1000, 100, 20)  # p90 is 100 minutes
        self.assertEqual(self.mood(usual + [run("q", -101)]), "hard")
        self.assertEqual(self.mood(usual + [run("q", -100)]), "normal")
        self.assertEqual(self.mood(usual + [run("q", -500, gpus=4)]), "unknown")
        self.assertEqual(self.mood([run("q", -500)]), "unknown")

    def test_mood_without_a_usual_wait(self):
        """Most requests of three days still wait: that takes longer than anybody has seen, ten hours at least.
        What is quicker than that by far is easy all the same, but nothing can be said to be slower."""
        standing = [run("q%d" % i, -600) for i in range(20)]
        for some, mood in (([], "unknown"), (self.started(100, 5, 3), "easy"), (self.started(100, 360, 3), "easy"),
                           (self.started(100, 361, 3), "unknown"), (self.started(100, 499, 3), "unknown")):
            self.assertEqual(self.mood(standing + some), mood, some[:1])
        c = self.cluster(standing)
        self.assertEqual((c["mood_text"], c["wait_now"]), ("说不准", {"n": 0, "p50": None, "usual_p50": None}))

    def test_mood_after_a_wave(self):
        for ago, mood in ((19.9, "reclaiming"), (20, "easy")):
            runs = self.started(1000, 100, 20) + self.started(100, 5, 3) + [
                run("w%d" % i, -300, -200, -ago - i / 60.0) for i in range(5)]
            self.assertEqual(self.mood(runs), mood, ago)
        # One on another cluster says nothing about this one.
        runs = self.started(100, 5, 3) + [run("w%d" % i, -300, -200, -5, cluster=B) for i in range(5)]
        out = {c["name"]: c["mood"] for c in self.answer(runs)["clusters"]}
        self.assertEqual(out, {A: "easy", B: "reclaiming"})

    def test_submit(self):
        # a waits an hour and all are kept; b waits six minutes and one in five is there after an hour.
        slow = self.started(100, 60, 5)
        quick = [run("b%d" % i, -406, -400, -390, cluster=B) for i in range(4)] + [run("b", -406, -400, cluster=B)]
        out = self.answer(slow + quick)
        self.assertEqual([c["first_day_h"] for c in out["clusters"]], [23, 1.8])
        self.assertEqual(out["submit"], {"cluster": A, "reason": "要 1 张的请求一般等 1 小时。现在提交，24 小时里大约能跑 23 小时"})
        # After 23 hours in the queue one hour is left.
        out = self.answer(self.started(100, 1380, 5) + quick)
        self.assertEqual([c["first_day_h"] for c in out["clusters"]], [1, 1.8])
        self.assertEqual(out["submit"], {"cluster": B, "reason": "要 1 张的请求一般等 6 分钟。现在提交，24 小时里大约能跑 1.8 小时"})
        # Most of them still wait: there is no usual wait.
        out = self.answer(self.started(100, 60, 3) + [run("q%d" % i, -300) for i in range(4)])["submit"]
        self.assertEqual(out, {"cluster": A, "reason": "现在提交，24 小时里大约能跑 9.9 小时"})

    def test_submit_does_not_depend_on_the_page(self):
        runs = self.started(100, 60, 5) + [run("b%d" % i, -406, -400, -390, cluster=B) for i in range(5)]
        for hours in (1, 24, 72, 336):
            out = self.answer(runs, hours=hours)
            self.assertEqual([c["first_day_h"] for c in out["clusters"]] + [out["submit"]["cluster"]], [23, .2, A], hours)

    def test_submit_during_a_wave(self):
        # a is easy at the moment and takes everything back after ten minutes. b is taking cards back right now, and
        # yet a request there works longer in a day.
        short = [run("a%d" % i, -1200 + 9 * i, -1000 + 9 * i, -990 + 9 * i) for i in range(20)]
        short += [run("n%d" % i, -55, -50, -40) for i in range(3)]
        long = [run("b%d" % i, -406, -400, cluster=B) for i in range(5)]
        wave = [run("w%d" % i, -206, -200, -5, cluster=B) for i in range(5)]
        out = self.answer(short + long + wave)
        self.assertEqual(pick(out["clusters"], "mood", "first_day_h"), [("easy", .2), ("reclaiming", 9)])
        self.assertEqual(out["submit"]["cluster"], B)

    def test_no_advice(self):
        # Nobody has run for an hour yet, too few runs, a debug cluster.
        self.assertIsNone(self.answer([])["submit"])
        self.assertIsNone(self.answer(self.started(50, 60, 5))["submit"])
        self.assertIsNone(self.answer(self.started(100, 60, 2))["submit"])
        self.assertEqual(self.answer(self.started(100, 60, 3))["submit"]["cluster"], A)
        self.assertIsNone(self.answer(self.started(100, 60, 5, cluster=DEBUG, quota="RESERVED"))["submit"])


class SpeedTests(unittest.TestCase):
    """The waits of the last days, and how fast the queue moves now."""

    def answer(self, runs):
        return a.forecast_answer(runs, grouper(runs), NOW, ME)

    def test_by_hand(self):
        curve = a.km([(10 * i * MIN, True) for i in range(1, 21)])  # after 20 minutes 18 of 20 are left, after 100 ten
        runs = [run("a", -200, -100),                   # was 20 minutes old when the three hours began, started at 100
                run("b", -60),                          # 14 of 20 wait that long
                run("c", -400, -181), run("d", -9, -8, gpus=2), run("e", -9, -8, quota="RESERVED")]
        self.assertAlmostEqual(a._speed(runs, NOW, curve), 11 / (10 + math.log(18 / 10.0) + math.log(20 / 14.0)))
        # Longer than all of them: the curve is at zero, and the number stays one.
        self.assertAlmostEqual(a._speed([run("q", -170)] * 9 + [run("q", -300)], NOW, curve),
                               10 / (10 + 9 * math.log(20 / 3.0) + math.log(8 / 20.0 / .001)))
        self.assertEqual(a._speed([], NOW, curve), 1)

    def test_what_it_does(self):
        model = a.wait_model([run("r%d" % i, -900, -900 + 10 * i) for i in range(1, 11)], NOW, NOW - DAY, A, 1)
        # At half the speed a quarter is left when half of them should be: after 80 minutes, not after 50.
        self.assertEqual(a.eta(model, 0, .5), {"p20": 40, "p50": 80, "p80": 100, "n": 10})
        self.assertEqual(a.eta(model, 0, 2), {"p20": 20, "p50": 30, "p80": 60, "n": 10})
        # Of the seven that waited longer than half an hour five are left after 20 minutes more.
        self.assertAlmostEqual(a._chance(model, 30 * MIN, 20), 2 / 7.0)
        self.assertAlmostEqual(a._chance(model, 30 * MIN, 20, .5), 1 - (5 / 7.0) ** .5)
        self.assertEqual(a._chance(model, 80 * MIN, 20, .5), 0)

    def test_a_queue_that_stands_still(self):
        """For three days a request has waited for ten minutes, and for three hours none has been started. Then a new one
        does not start in ten minutes, and /api/spot says the same."""
        runs = [run("s%d" % i, -4300 + 20 * i, -4300 + 20 * i + 5 + i % 11, user=YOU) for i in range(205)]
        still = runs + [run("q%d" % i, -175 + 9 * i) for i in range(19)]
        self.assertEqual(self.answer(runs)["whatif"][0]["p50"], 10)
        out, spot = self.answer(still), a.spot_answer(still, grouper(still), NOW, 72, ME)["clusters"][0]
        self.assertEqual((spot["mood"], spot["wait_now"]["p50"]), ("hard", None))
        self.assertEqual((out["whatif"][0]["p50"], out["whatif"][0]["p80"]), (None, None))
        self.assertEqual({j["p50"] for j in out["jobs"]}, {None})
        self.assertLess(out["supply"][0]["expected"][-1], 2)
        # A standard request waits for a quota: how the spot queue moves says nothing about it.
        standard = [r._replace(quota="RESERVED") for r in runs] + [run("std", -1, quota="RESERVED")]
        self.assertEqual([j["p50"] for j in self.answer(standard + still)["jobs"] if j["name"] == "std"], [9])
        debug = [r._replace(cluster=DEBUG) for r in still]
        self.assertEqual(self.answer(debug)["whatif"][0]["p50"], 10)

    def test_one_figure_for_the_wait_of_now(self):
        """What a page says of a cluster, a notice of it and the forecast of a new request for one card is one figure,
        and the forecasts of those in the queue go with it."""
        for seed in range(12):
            rnd, runs = random.Random(seed), []
            for i in range(rnd.choice((15, 60, 400))):
                created, wait = -rnd.uniform(0, 4000), rnd.expovariate(1 / 50.0)
                if created > -400:
                    wait *= rnd.choice((.2, 1, 5))
                runs.append(run("r%d" % i, created, created + wait if created + wait <= 0 else None, user=YOU))
            mine = [run("mine", -1)]
            now = a.spot_answer(runs + mine, grouper(runs), NOW, 24, ME)["clusters"][0]["wait_now"]
            out = self.answer(runs + mine)
            row, job = out["whatif"][0], out["jobs"][0]
            self.assertEqual((row["cluster"], row["gpus"]), (A, 1))
            self.assertEqual(row["p50"], now["p50"] if row["n"] >= 3 else None, seed)
            if row["p50"] is not None:
                self.assertLessEqual(row["p20"], row["p50"])
                self.assertLessEqual(row["p50"], row["p80"] or 1e9)
                if len(runs) == 400:  # with a curve that has many steps
                    self.assertLess(abs(math.log((job["p50"] + 2) / (row["p50"] + 2))), .25, seed)

    def test_a_wait_told_by_hardly_any_start(self):
        """One request that was lucky says nothing. The usual wait does, until somebody has stood there for longer."""
        usual = [run("s%d" % i, -2000, -2000 + 5 * i, user=YOU) for i in range(1, 41)]

        def told(*more):
            return a.spot_answer(usual + list(more), grouper(usual), NOW, 72, ME)["clusters"][0]["wait_now"]
        self.assertEqual(told(), {"n": 0, "p50": 100, "usual_p50": 100})
        self.assertEqual(told(run("lucky", -20, -19))["n"], 1)
        self.assertGreater(told(run("lucky", -20, -19))["p50"], 80)
        self.assertGreater(told(run("q", -90))["p50"], 95)
        self.assertIsNone(told(run("q", -400))["p50"])

    def test_a_queue_at_a_quarter_of_its_pace(self):
        # As in MovingTests: requests waited for an hour on average, in the last three hours for four.
        rnd, runs = random.Random(11), []
        for i in range(12000):
            created = -rnd.uniform(0, 3600)
            started = created + rnd.expovariate(1 / 60.0)
            if started > -180:
                started = max(created, -180) + rnd.expovariate(1 / 240.0)
            runs.append(run("r%d" % i, created, started if started <= 0 else None, user=YOU))
        model = a.wait_model(runs, NOW, NOW - 60 * HOUR, A, 1)
        self.assertAlmostEqual(a._speed(runs, NOW, model.curve), .25, delta=.03)
        self.assertAlmostEqual(self.answer(runs)["whatif"][0]["p50"], 240 * math.log(2), delta=20)
        self.assertAlmostEqual(a.eta(model, 0)["p50"], 60 * math.log(2), delta=5)


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.done = [run("s%d" % i, -900, -900 + 10 * i, user=YOU) for i in range(1, 21)]

    def answer(self, runs):
        return a.forecast_answer(runs, grouper(runs), NOW, ME)

    def test_my_queue(self):
        runs = self.done + [run("new", -5, label="rm-1"), run("old", -100, gpus=2), run("theirs", -100, user=YOU),
                            run("busy", -100, -90), run("far", -3000, cluster=B)]
        out = self.answer(runs)
        self.assertEqual(pick(out["jobs"], "name", "project", "cluster", "gpus", "waited_min"),
                         [("old", "agent", A, 2, 100), ("new", "rm", A, 1, 5), ("far", "agent", B, 1, 3000)])
        self.assertEqual(set(out["jobs"][0]), {"key", "name", "display_name", "project", "cluster", "quota", "gpus",
                                               "waited_min", "p20", "p50", "p80", "n", "usual", "overtaken"})
        self.assertIsNone(out["jobs"][-1]["p50"])
        self.assertEqual(pick(out["whatif"], "cluster", "gpus"), [(c, g) for c in (A, B) for g in (1, 2, 4, 8)])
        # Of the 23 for one GPU, 20 started after 10, 20, ... 200 minutes, one after 10, two still wait.
        self.assertEqual((out["whatif"][0]["n"], out["whatif"][0]["p50"], out["whatif"][4]["p50"]), (23, 100, None))

    def test_a_new_request_of_another_size(self):
        # Every size of a node has its row, and only requests for just as many cards tell it. Standard ones stand in
        # another line, and nobody asks a node for three.
        runs = self.done + [run("t%d" % i, -900, -900 + 30 * i, gpus=2) for i in range(1, 4)]
        runs += [run("f%d" % i, -900, -800, gpus=4) for i in range(2)]
        runs += [run("f", -900, -800, gpus=4, quota="RESERVED")]
        runs += [run("d%d" % i, -900, -800, gpus=3) for i in range(30)]
        whatif = self.answer(runs)["whatif"]
        self.assertEqual(pick(whatif, "gpus", "p50", "n"), [(1, 100, 20), (2, 60, 3), (4, None, 2), (8, None, 0)])
        self.assertEqual({len(x) for x in whatif}, {6})
        # Those that still wait are counted, and waited for longer than that: two of the four started within an hour.
        whatif = self.answer(runs + [run("t", -100, gpus=2)])["whatif"]
        self.assertEqual(pick(whatif, "gpus", "p50", "n")[1], (2, 60, 4))
        # What was asked before these days does not count.
        old = [run("o%d" % i, -20000, -10000, gpus=8) for i in range(30)]
        self.assertEqual(pick(self.answer(runs + old)["whatif"], "n"), [(20,), (3,), (2,), (0,)])

    def test_a_new_request_on_a_debug_cluster(self):
        """It has one line for all quotas and few requests: for one card all of them speak, and a larger size has a row
        when many asked for it."""
        runs = [r._replace(cluster=DEBUG) for r in self.done[:10]]
        runs += [run("f%d" % i, -900, -800, gpus=4, cluster=DEBUG, quota=("SPOT", "RESERVED")[i % 2])
                 for i in range(20)]
        self.assertEqual(pick(self.answer(runs)["whatif"], "gpus", "n"), [(1, 30), (4, 20)])
        self.assertEqual(pick(self.answer(runs[:-1])["whatif"], "gpus", "n"), [(1, 29)])

    def usual(self, runs, *waiting):
        return [j["usual"] for j in self.answer(runs + list(waiting))["jobs"]]

    def test_the_usual_wait(self):
        # Ten in three days, the request itself among them: nine that took 10 to 90 minutes, and it still waits.
        nine = [run("n%d" % i, -900, -900 + 10 * i, user=YOU, gpus=2) for i in range(1, 10)]
        want = {"gpus": 2, "n": 10, "p50": 50, "p80": 80, "p90": 90, "days": 3}
        self.assertEqual(self.usual(nine, run("q", -300, gpus=2)), [want])
        # Of another size, in another line, on another cluster, or a week ago: none of these counts beside ten of them.
        others = [run("o%d" % i, -900, -300, gpus=2, **kw) for i, kw in enumerate(
            [{"quota": "RESERVED"}, {"cluster": B}] * 9)] + [run("big%d" % i, -900, -300, gpus=4) for i in range(30)]
        others += [run("old%d" % i, -7 * 1440, -6 * 1440, gpus=2) for i in range(30)]
        self.assertEqual(self.usual(nine + others, run("q", -300, gpus=2)), [want])
        # With one less those of two weeks are asked: 8 of 38 were started within 80 minutes, the rest took a day.
        self.assertEqual(self.usual(nine[:8] + others, run("q", -300, gpus=2)),
                         [{"gpus": 2, "n": 39, "p50": 1440, "p80": 1440, "p90": 1440, "days": 14}])
        # Fewer than three in two weeks, it among them, say nothing.
        self.assertEqual(self.usual(nine[:1], run("q", -300, gpus=2)), [None])
        self.assertEqual(self.usual(nine[:2], run("q", -300, gpus=2)),
                         [{"gpus": 2, "n": 3, "p50": 20, "p80": None, "p90": None, "days": 14}])
        fortnight = [run("f%d" % i, -14 * 1440 - 1, -10000, gpus=2) for i in range(9)]
        self.assertEqual(self.usual(nine[:1] + fortnight, run("q", -300, gpus=2)), [None])

    def test_the_usual_wait_is_not_corrected(self):
        """When the queue has stood still for three hours a new request is late, and what is usual stays as it was."""
        runs = self.done + [run("s%d" % i, -170, user=YOU) for i in range(9)]
        job = self.answer(runs + [run("q", -30)])["jobs"][0]
        spot = a.spot_answer(runs + [run("q", -30)], grouper(), NOW, 72, ME)["clusters"][0]["waits"][0]
        self.assertEqual(job["usual"], dict({k: spot[k] for k in ("gpus", "n", "p50", "p80", "p90")}, days=3))
        self.assertGreater(job["p50"], 100)

    def test_usual_on_a_debug_cluster(self):
        # One line for spot and standard requests.
        runs = [run("d%d" % i, -900, -890, cluster=DEBUG, quota=("SPOT", "RESERVED")[i % 2]) for i in range(10)]
        self.assertEqual(self.usual(runs, run("q", -5, cluster=DEBUG))[0]["n"], 11)

    def test_who_went_first(self):
        q = run("q", -100, gpus=2)
        runs = [run("a", -90, -80), run("b", -90, -80, gpus=2, user=YOU), run("c", -99, -10, -5, gpus=8),
                run("before", -101, -50, gpus=2), run("same", -100, -50, gpus=2), run("waits", -90, gpus=2),
                run("gone", -90, None, -20, phase="stopped"), run("std", -90, -80, quota="RESERVED"),
                run("other", -90, -80, cluster=B)]
        def overtaken(some):
            return {j["name"]: j["overtaken"] for j in self.answer(some)["jobs"]}["q"]
        self.assertEqual(overtaken(runs + [q]), {"n": 3, "same": 2})
        self.assertEqual(overtaken([q]), {"n": 0, "same": 0})
        # On a debug cluster all of them stand in the same line.
        self.assertEqual(overtaken([r._replace(cluster=DEBUG) for r in runs + [q]]), {"n": 5, "same": 2})

    def test_who_went_first_against_every_pair(self):
        found = 0
        for seed in range(12):
            runs = random_runs(seed, n=900)
            for job in self.answer(runs)["jobs"]:
                q = next(r for r in runs if r.key == job["key"])
                later = [r for r in runs if r.cluster == q.cluster and (q.cluster == DEBUG or r.quota == q.quota)
                         and None not in (r.created, r.started) and r.created > q.created]
                self.assertEqual(job["overtaken"], {"n": len(later), "same": sum(r.gpus >= q.gpus for r in later)})
                found += len(later)
        self.assertGreater(found, 100)

    def test_what_is_needed(self):
        """The runs since forecast_runs_since() say as much as all there are."""
        for seed in range(6):
            runs = random_runs(seed, n=900, days=40)
            lately = [r for r in runs if end_of(r) >= a.forecast_runs_since(NOW)]
            self.assertLess(len(lately), len(runs))
            g = grouper(runs)
            self.assertEqual(a.forecast_answer(lately, g, NOW, ME), a.forecast_answer(runs, g, NOW, ME))

    def test_supply(self):
        runs = self.done + [run("q", -45, gpus=2)]
        out = self.answer(runs)["supply"]
        self.assertEqual([s["cluster"] for s in out], [A])
        self.assertEqual(out[0]["at"][0], 0)
        # 16 of the 20 waited longer than 45 minutes; the tenth of those started 155 minutes later.
        expected = dict(zip(out[0]["at"], out[0]["expected"]))
        self.assertEqual([expected[m] for m in (0, 10, 60, 180, 720)],
                         [0, round(2 * 1 / 16.0, 1), round(2 * 6 / 16.0, 1), 2, 2])
        self.assertEqual(out[0]["expected"], sorted(out[0]["expected"]))
        # One that has waited longer than all others adds nothing.
        self.assertEqual(set(self.answer(self.done + [run("q", -899)])["supply"][0]["expected"]), {0})

    def test_only_the_last_days_count(self):
        # Runs that began long ago and still go on are in the store's answer too. They waited in another queue.
        old = [run("o%d" % i, -20000, -10000) for i in range(30)]
        out = self.answer(self.done + old + [run("q", 0)])
        self.assertEqual((out["jobs"][0]["n"], out["jobs"][0]["p50"]), (21, 100))

    def test_the_line_a_request_stands_in(self):
        spot = [run("s%d" % i, -900, -890) for i in range(20)]
        standard = [run("r%d" % i, -900, -700, quota="RESERVED") for i in range(20)]
        out = self.answer(spot + standard + [run("qs", -1), run("qr", -1, quota="RESERVED")])
        self.assertEqual(pick(out["jobs"], "name", "p50"), [("qs", 9), ("qr", 199)])
        # A debug cluster has one line for all.
        debug = [r._replace(cluster=DEBUG) for r in spot[:10] + standard[:10]]
        debug.append(run("q", -1, cluster=DEBUG, quota="RESERVED"))
        self.assertEqual(self.answer(debug)["jobs"][0]["n"], 21)
        self.assertEqual(self.answer(debug)["whatif"][0]["n"], 21)


class RunsTests(unittest.TestCase):
    def answer(self, runs, hours=1, scope="mine", **kw):
        out = a.runs_answer(runs, grouper(runs), NOW, hours, scope, ME, **kw)
        return out, [dict(zip(out["fields"], row)) for row in out["rows"]]

    def test_the_window(self):
        runs = [run("over", -300, -200, -60), run("inside", -300, -200, -59.9), run("runs", -300, -200),
                run("waits", -300), run("left", -300, None, -30), run("kept", None, -30), run("back", -20, -10, -15),
                run("lost", -90, None, None, "failed")]
        out, rows = self.answer(runs)
        # Newest first. One that began with its start has no known request.
        self.assertEqual([r["name"] for r in rows], ["back", "kept", "inside", "left", "runs", "waits"])
        self.assertEqual(pick([out], "from", "to", "now", "scope", "truncated"),
                         [(NOW - HOUR, NOW, NOW, "mine", False)])
        self.assertEqual(rows[1]["created"], None)

    def test_columns(self):
        runs = [run("x", -30, -20.51, -10, label="rm-1"), run("y", -30, -20, user=YOU)]
        out, rows = self.answer(runs)
        self.assertEqual(out["fields"], ["key", "name", "display_name", "project", "cluster", "quota", "gpus", "mig",
                                         "created", "started", "ended", "phase", "reclaimed", "util", "samples",
                                         "near"])
        self.assertEqual(rows, [{"key": "x:u1", "name": "x", "display_name": "rm-1", "project": "rm", "cluster": A,
                                 "quota": "SPOT", "gpus": 1, "mig": 0, "created": NOW - 1800,
                                 "started": round(NOW - 20.51 * 60), "ended": NOW - 600, "phase": "failed",
                                 "reclaimed": True, "util": None, "samples": 0, "near": None}])
        self.assertIsInstance(rows[0]["started"], int)
        self.assertEqual([p["id"] for p in out["projects"]], ["rm"])
        out, rows = self.answer(runs, scope="all")
        self.assertEqual(pick(rows, "user", "project", "reclaimed"), [(ME, "rm", True), (YOU, None, False)])
        self.assertEqual([p["id"] for p in out["projects"]], ["rm"])

    def test_a_slice_is_not_a_run_without_a_card(self):
        runs = [run("slice", -30, -20, gpus=0)._replace(mig=2), run("cpu", -30, -20, gpus=0), run("card", -30, -20)]
        self.assertEqual({r["name"]: (r["gpus"], r["mig"]) for r in self.answer(runs)[1]},
                         {"slice": (0, 2), "cpu": (0, 0), "card": (1, 0)})

    def test_what_a_run_made_of_its_cards(self):
        """Over the whole of it, however short the range is, and by one question for all of them."""
        runs = [run("x", -300, -290, gpus=2), run("y", -200, -190, -100, "succeeded"), run("new", -50, -40),
                run("q", -9), run("yours", -300, -299, user=YOU)]
        asked, sums = [], {"x:u1": (1232.0, 40), "y:u1": (0.0, 3), "yours:u1": (500.0, 10)}

        def use(since):
            asked.append(since)
            return sums
        for hours in (1, 24):
            rows = {r["name"]: (r["util"], r["samples"]) for r in self.answer(runs, hours, "all", use=use)[1]}
            self.assertEqual((rows["x"], rows["new"], rows["q"]), ((30.8, 40), (None, 0), (None, 0)))
            # Nobody samples the cards of others: a zero would say that they had no reading.
            self.assertEqual(rows["yours"], (None, None))
        self.assertEqual(rows["y"], (0, 3))
        # From well before the start of the oldest: the clocks may differ, and in a longer list it is not the oldest.
        self.assertEqual(asked, [NOW - 350 * 60] * 2)
        self.answer(runs[3:], 24, "all", use=use)
        self.answer([], use=use)
        self.assertEqual(len(asked), 2)

    def near(self, runs, coverage_from=NOW - 9 * DAY, **kw):
        rows = self.answer(runs, 24, "all", coverage_from=coverage_from, **kw)[1]
        return {r["name"]: r["near"] for r in rows if r["name"][0] == "m"}

    def test_what_others_lost_at_the_same_time(self):
        mine = [run("m", -300, -290, -200)]
        there = [run("a", -300, -290, -205, user=YOU, gpus=2), run("b", -300, -290, -195, user=YOU, gpus=3)]
        away = [run("c", -300, -290, -205.1, user=YOU), run("d", -300, -290, -194.9, user=YOU),
                run("e", -300, -290, -200, user=YOU, cluster=B), run("f", -300, -290, -200, "stopped", user=YOU),
                run("g", -300, -290, -200, user=YOU, quota="RESERVED"), run("h", -300, None, -200, "failed", user=YOU)]
        # Within five minutes before and after it, cards of others only, and no wave is needed for it.
        self.assertEqual(self.near(mine + there + away), {"m": 5})
        self.assertEqual(self.near(mine + away), {"m": 0})
        self.assertEqual(self.near(mine + [run("m2", -300, -290, -199, gpus=8)]), {"m": 0, "m2": 0})
        # One that was not taken back has none, and nothing is said about the runs of others.
        rest = [run("m3", -300, -290, -200, "succeeded"), run("m4", -300, -290), run("m5", -300, None, -200, "failed"),
                run("m6", -300, -290, -200, quota="RESERVED")]
        self.assertEqual(self.near(rest + there), {"m3": None, "m4": None, "m5": None, "m6": None})
        rows = self.answer(mine + there, 24, "all", coverage_from=NOW - 9 * DAY)[1]
        self.assertEqual({r["name"]: r["near"] for r in rows if r["user"] == YOU}, {"a": None, "b": None})

    def test_what_others_lost_is_not_always_known(self):
        mine, theirs = [run("m", -300, -290, -200)], [run("a", -300, -290, -201, user=YOU, gpus=2)]
        self.assertEqual(self.near(mine + theirs, None), {"m": None})
        self.assertEqual(self.near(mine + theirs, show_other_users=False), {"m": None})
        # The records begin within these five minutes. On their first day those are missing that had been asked for
        # before it: whoever is seen was hit, but that nobody is seen says nothing.
        for minutes, some, none in ((204, None, None), (205, 2, None), (200 + 1439, 2, None), (200 + 1440, 2, 0)):
            known = NOW - minutes * MIN
            self.assertEqual((self.near(mine + theirs, known), self.near(mine, known)),
                             ({"m": some}, {"m": none}), minutes)
        # What ended a moment ago: the others may still follow.
        late = [run("m", -300, -290, -4.9)]
        self.assertEqual(self.near(late), {"m": None})
        self.assertEqual(self.near(late + [run("a", -300, -290, -6, user=YOU)]), {"m": 1})
        self.assertEqual(self.near([run("m", -300, -290, -5)]), {"m": 0})

    def test_a_run_never_ends_before_it_starts(self):
        """It lasted no time, as in every other figure: a bar cannot have a length below zero."""
        out, rows = self.answer([run("odd", -70, -50, -52), run("left", -40, None, -45, "stopped"), run("runs", -30, -20)])
        self.assertEqual(pick(rows, "name", "started", "ended"),
                         [("runs", NOW - 20 * 60, None), ("left", None, NOW - 40 * 60),
                          ("odd", NOW - 50 * 60, NOW - 50 * 60)])

    def test_others_may_be_hidden(self):
        runs = [run("w%d" % i, -50, -40, -10, user=YOU) for i in range(4)] + [run("m", -50, -40, -9)]
        out, rows = self.answer(runs, scope="all", show_other_users=False)
        self.assertEqual([r["user"] for r in rows], [ME])
        # A wave is still counted over everybody, and so it is when only my runs are asked for.
        self.assertEqual(pick(out["waves"], "gpus", "mine_gpus", "projects"), [(5, 1, {"agent": 1})])
        self.assertEqual(self.answer(runs)[0]["waves"], out["waves"])
        self.assertEqual((out["waves"][0]["t"], out["waves"][0]["t_end"]), (NOW - 600, NOW - 540))

    def test_not_more_than_can_be_drawn(self):
        runs = [run("r%d" % i, -50 + i / 1000.0) for i in range(12)]
        old, a.MAX_RUNS = a.MAX_RUNS, 10
        try:
            out, rows = self.answer(runs)
            exactly = self.answer(runs[:10])[0]["truncated"]
        finally:
            a.MAX_RUNS = old
        self.assertEqual((len(rows), out["truncated"], rows[0]["name"], rows[-1]["name"]), (10, True, "r11", "r2"))
        self.assertFalse(exactly)

    def test_without_an_account(self):
        out = a.runs_answer([run("x", -9, user="")], grouper(), NOW, 1, "mine", "")
        self.assertEqual((out["rows"], out["projects"]), ([], []))


def sample(r, minutes, util, mem=50.0, gpu=0, worker="w0", temp=60.0, power=500.0):
    return (NOW + minutes * MIN, "%s|%s" % (r.key, worker), gpu, r.key, util, mem, temp, power)


class MatrixTests(unittest.TestCase):
    def answer(self, runs, samples, hours=1, now=NOW, **kw):
        samples = sorted(samples, key=lambda s: (s[1], s[2], s[0]))
        return a.matrix_answer(runs, samples, grouper(runs), now, hours, ME, **kw)

    def values(self, runs, samples, **kw):
        return self.answer(runs, samples, **kw)["cards"][0]["util"]

    def test_buckets(self):
        r = run("x", -90, -80)
        out = self.answer([r], [sample(r, -5, 10), sample(r, -3, 21, mem=60), sample(r, -.1, 40),
                                sample(r, -10.1, None)], now=NOW - 1)
        # NOW is a full five minutes: the last bucket ends there.
        self.assertEqual((out["from"], out["step"], out["n"], out["now"]), (NOW - HOUR, 300, 12, NOW - 1))
        card = out["cards"][0]
        # The average of 10, 21 and 40, and of 50, 60 and 50.
        self.assertEqual((len(card["util"]), card["util"][-1], card["mem"][-1]), (12, 23.7, 53.3))
        self.assertEqual((card["util"][-3], card["mem"][-3]), (None, 50))
        self.assertEqual(pick([card], "key", "job", "uid", "worker", "gpu", "gpus", "project"),
                         [("x:u1|w0#0", "x", "u1", "w0", 0, 1, "agent")])
        self.assertEqual(pick([card], "started", "ended", "temp", "power"), [(NOW - 4800, None, 60, 500)])

    def test_the_bucket_of_each_sample(self):
        r = run("x", -90, -80)
        # On the edge a sample belongs to the bucket that begins there.
        s = [sample(r, -40, 7), sample(r, -35, 8), sample(r, -30.01, 9), sample(r, -15, 1)]
        self.assertEqual(self.values([r], s, now=NOW - 1), [None] * 4 + [7, 8.5] + [None] * 3 + [1, None, None])

    def test_rounds_are_not_exactly_five_minutes_apart(self):
        r = run("x", -900, -800)
        rnd = random.Random(2)
        times, t = [], -70.0
        while t < 0:
            times.append(t)
            t += rnd.uniform(4.6, 5.9)
        for now in (NOW - 1, NOW + 100, NOW + 299):
            self.assertNotIn(None, self.values([r], [sample(r, m, 50) for m in times], now=now))

    def test_a_gap_is_empty(self):
        r = run("x", -900, -800)
        # Every five minutes, except for twenty minutes in the middle, and nothing in the last ten.
        times = [m for m in range(-60, -10, 5) if not -40 < m < -20]
        out = self.values([r], [sample(r, m + .5, -m) for m in times], now=NOW - 1)
        self.assertEqual(out, [60, 55, 50, 45, 40, None, None, None, 20, 15, None, None])

    def test_a_missed_round_shows_the_value_before(self):
        r = run("x", -900, -800)
        # One round came a minute late, and a whole bucket went without a sample.
        s = [sample(r, m, 10) for m in (-50.5, -45.5, -40.5)] + [sample(r, m, 90, mem=80) for m in (-34.5, -29.5)]
        card = self.answer([r], s, now=NOW - 1)["cards"][0]
        self.assertEqual((card["util"][2:7], card["mem"][3:6]), ([10, 10, 10, 90, 90], [50, 50, 80]))
        # Nor do the buckets tell when it was read last: the round of ten minutes ago failed here.
        card = self.answer([r], [sample(r, m, 10) for m in (-24.5, -19.5, -14.5)], now=NOW - 600)["cards"][0]
        self.assertEqual((card["util"][-1], card["read_at"]), (10, NOW - 870))
        self.assertIsNone(self.answer([r], [])["cards"][0]["read_at"])

    def test_nothing_before_the_first_sample_or_after_the_end(self):
        r = run("x", -900, -40, -22)
        s = [sample(r, m, 9) for m in (-38, -33, -28, -23)]
        self.assertEqual(self.answer([r], s)["cards"], [])
        out = self.answer([r], s, ended=True, now=NOW - 1)["cards"]
        self.assertEqual(out[0]["util"], [None] * 4 + [9, 9, 9, 9] + [None] * 4)
        self.assertEqual((out[0]["ended"], out[0]["temp"]), (NOW - 22 * 60, 60))
        # Over before the first bucket, which begins up to five minutes after the hour that was asked for.
        r = run("x", -900, -400, -57)
        for now, n in ((NOW - 1, 1), (NOW + 200, 0)):
            self.assertEqual(len(self.answer([r], [sample(r, -57.5, 9)], ended=True, now=now)["cards"]), n)
        # One that is over and was never sampled has nothing to show.
        self.assertEqual(self.answer([run("x", -900, -40, -22)], [], ended=True)["cards"], [])

    def test_a_reading_goes_out_of_date(self):
        r = run("x", -900, -800)
        for ago, temp in ((14.9, 60), (15.1, None)):
            card = self.answer([r], [sample(r, -ago - m, 9) for m in (0, 5, 10)])["cards"][0]
            self.assertEqual((card["temp"], card["power"]), (temp, temp and 500), ago)
        # It stays good for longer where the rounds are further apart, whether that is wanted or just so.
        rare = [sample(r, m, 9) for m in (-49, -37, -25)]
        self.assertEqual(self.answer([r], rare)["cards"][0]["temp"], 60)
        self.assertEqual(self.answer([r], rare[-1:], period=600)["cards"][0]["temp"], 60)
        self.assertIsNone(self.answer([r], rare[-1:])["cards"][0]["temp"])

    def test_what_a_card_does_now(self):
        r = run("x", -90, -80)

        def state(*readings, **kw):
            """Readings five minutes apart, the last a minute old: utilisation, or (utilisation, memory)."""
            some = [sample(kw.get("run", r), 5 * (i + 1 - len(readings)) - kw.get("ago", 1),
                           *(x if isinstance(x, tuple) else (x,))) for i, x in enumerate(readings)]
            card = self.answer([kw.get("run", r)], some, ended=True)["cards"][0]
            self.assertEqual(card["low_since"] is None, card["state"] in ("ok", "none"))
            return card["state"], card["low_since"] and (card["low_since"] - NOW) // 60

        self.assertEqual(state(90, 90), ("ok", None))
        self.assertEqual(state(90, 0, 0), ("stall", -6))
        self.assertEqual(state(0, 90, 4.9, 0, 0), ("stall", -11))
        self.assertEqual(state((0, 90), (0, 9.9)), ("idle", -6))
        self.assertEqual(state((0, 9.9), (0, 10)), ("stall", -6))
        # One low sample is not enough, although the bucket under way repeats it.
        self.assertEqual((state(90, 0), state(0), state(0, 5)), (("ok", None),) * 3)
        card = self.answer([r], [sample(r, -6, 90), sample(r, -1.5, 0)], now=NOW + 60)["cards"][0]
        self.assertEqual((card["util"][-2:], card["state"]), ([0, 0], "ok"))
        # Not measured, or too long ago; how much memory it holds is not known; it is loading; it is over.
        self.assertEqual((state(None), state(0, 0, None), state(0, 0, ago=16)), (("none", None),) * 3)
        self.assertEqual(state((0, None), (0, None)), ("ok", None))
        self.assertEqual(state(0, 0, run=run("new", -90, -14.9)), ("ok", None))
        self.assertEqual(state(0, 0, run=run("new", -90, -15)), ("stall", -6))
        self.assertEqual(state(0, 0, run=run("over", -90, -80, -.5)), ("none", None))
        self.assertEqual(pick(self.answer([r], [])["cards"], "state", "low_since", "longer"), [("none", None, False)])

        # It was low in every sample there is, and ran long before the first: nobody knows since when.
        def longer(run, *readings):
            some = [sample(run, 5 * (i + 1 - len(readings)) - 1, u) for i, u in enumerate(readings)]
            return self.answer([run], some)["cards"][0]["longer"]
        self.assertEqual([longer(r, 0, 0), longer(r, 90, 0, 0), longer(r, 90, 90), longer(run("new", -90, -20), 0, 0, 0)],
                         [True, False, False, False])

    def since_when(self, run, every, hours, cards=1, now=NOW, ended=False):
        """What /api/gpu/matrix says of the last cards of ``run``, and what it had to look up for that, when the
        database has ``every`` sample."""
        asked = []

        def read(since, key):
            asked.append((since, key))
            return sorted((s for s in every if s[0] >= since and s[3] == key), key=lambda s: (s[1], s[2], s[0]))
        out = self.answer([run], [s for s in every if s[0] >= a.matrix_since(now, hours)], hours=hours, now=now,
                          ended=ended, older=a.LookBack(read, now))["cards"]
        self.assertEqual(len(out), cards)
        return pick(out, "state", "low_since", "longer"), asked

    def test_since_when_does_not_depend_on_the_range(self):
        """A card that has not computed for 12.6 hours has done so on every page."""
        r = run("x", -5000, -4990)
        for first, longer in ((-755, False), (-4300, False), (-4320, True), (-4900, True)):
            every = [sample(r, m, 0 if m >= first else 80) for m in range(-4900, 0, 5)]
            low_since = NOW + max(first, -72 * 60) * 60
            for hours in (1, 6, 12, 13, 24, 71, 72, 73, 336):
                told, asked = self.since_when(r, every, hours)
                self.assertEqual(told, [("stall", low_since, longer)], (first, hours))
                # Asked only when the samples of the page do not show it working.
                self.assertEqual(asked, [] if a.matrix_since(NOW, hours) < NOW + max(first, -4320) * 60 else
                                 [(NOW - 72 * HOUR, "x:u1")], (first, hours))
        # One that has always been low, since it began.
        r = run("x", -900, -890)
        every = [sample(r, m, 0, mem=1) for m in range(-885, 0, 5)]
        for hours in (1, 6, 72):
            self.assertEqual(self.since_when(r, every, hours)[0], [("idle", NOW - 885 * 60, False)], hours)

    def test_what_is_looked_up(self):
        """One question for a run with cards that do not compute, however many it has, and none for the others."""
        r = run("x", -5000, -4990, gpus=3)
        every = [sample(r, m, 0 if m >= (-900, -1200)[g] else 80, gpu=g) for m in range(-3000, 0, 5) for g in range(2)]
        every += [sample(r, m, 90, gpu=2) for m in range(-3000, 0, 5)]
        told, asked = self.since_when(r, every, 6, 3)
        ok, none = ("ok", None, False), ("none", None, False)
        self.assertEqual((told, len(asked)), ([("stall", NOW - 54000, False), ("stall", NOW - 72000, False), ok], 1))
        self.assertEqual(self.since_when(r, every[-600:], 6, 3), ([none, none, ok], []))
        # It may have been working just before the samples that were read for the page.
        r = run("x", -5000, -4990)
        some = [sample(r, m, 0 if m >= -1 else 80) for m in (-11, -6, -1)]
        self.assertEqual(self.since_when(r, some, 6), ([("ok", None, False)], []))

    def test_a_pause_of_the_sampling_ends_the_look_back(self):
        """The panel was closed in between: what the card did then nobody knows, and so it is told on every page."""
        r = run("x", -5000, -4990)
        every = [sample(r, m, 0) for m in range(-2000, 0, 5) if not -800 < m < -700]
        for hours in (1, 6, 24, 72):
            self.assertEqual(self.since_when(r, every, hours)[0], [("stall", NOW - 700 * 60, True)], hours)

    def test_how_often_a_card_is_sampled_goes_by_the_last_hours(self):
        """Yesterday the rounds were an hour apart, today they are five minutes apart. How old a reading may be does not
        depend on how far back a page looks."""
        r = run("x", -5000, -4990)
        every = [sample(r, m, 90) for m in range(-4000, -400, 60)] + [sample(r, m, 90) for m in range(-320, -19, 5)]
        for hours in (1, 6, 24, 72):
            self.assertEqual(self.since_when(r, every, hours)[0], [("none", None, False)], hours)

    def test_the_courses_of_temperature_and_power(self):
        r, over = run("x", -90, -80), run("y", -90, -80, -30)
        s = [sample(r, -20, 9, temp=50.0, power=300.0), sample(r, -18, 9, temp=61.0, power=401.0),
             sample(r, -14, 9, temp=None, power=None), sample(r, -2, 9, temp=70.0), sample(over, -32, 9)]
        more = self.answer([r, over], s, now=NOW - 1, more=True, ended=True)["cards"]
        none = [None] * 8
        self.assertEqual(more[0]["temps"], none + [55.5, None, None, 70])
        self.assertEqual(more[0]["powers"], none + [350.5, None, None, 500])
        self.assertEqual((more[1]["temps"], len(more[1]["powers"])), ([None] * 5 + [60] + [None] * 6, 12))
        # Without being asked for they are not there, and nothing else is different.
        plain = self.answer([r, over], s, now=NOW - 1, ended=True)["cards"]
        self.assertEqual([{k: v for k, v in c.items() if k not in ("temps", "powers")} for c in more], plain)
        self.assertEqual({len(c) for c in plain}, {len(more[0]) - 2})

    def test_cards_that_were_not_sampled(self):
        r, single, none = run("four", -90, -80, gpus=4), run("one", -90, -70), run("cpu", -90, -60, gpus=0)
        s = [sample(r, -2, 9, gpu=0), sample(r, -2, 9, gpu=1)]
        cards = self.answer([r, single, none, run("q", -9), run("yours", -90, -80, user=YOU)], s)["cards"]
        self.assertEqual(pick(cards, "job", "gpu", "worker"), [
            ("four", 2, ""), ("four", 3, ""), ("four", 0, "w0"), ("four", 1, "w0"), ("one", 0, "")])
        self.assertEqual([c["util"][-1] for c in cards], [None, None, 9, 9, None])
        self.assertEqual(len({c["key"] for c in cards}), 5)
        self.assertEqual((cards[0]["temp"], len(cards[0]["util"]), cards[0]["gpus"]), (None, 12, 4))

    def test_two_nodes(self):
        r = run("x", -90, -80, gpus=2)
        cards = self.answer([r], [sample(r, -2, 1, worker="w1"), sample(r, -2, 2, worker="w0")])["cards"]
        self.assertEqual([(c["worker"], c["gpu"], c["util"][-1]) for c in cards], [("w0", 0, 2), ("w1", 0, 1)])

    def test_order(self):
        runs = [run("o", -90, -89, label="7b"), run("late", -90, -20), run("rm", -90, -85, label="rm-1"),
                run("early", -90, -80)]
        self.assertEqual(pick(self.answer(runs, [])["cards"], "job", "project"),
                         [("early", "agent"), ("late", "agent"), ("rm", "rm"), ("o", "other")])

    def test_the_step(self):
        r = run("x", -9000, -8000)
        for hours, period, step, n in ((1, 60, 300, 12), (6, 300, 300, 72), (24, 300, 300, 288), (25, 300, 360, 250),
                                       (48, 300, 600, 288), (336, 300, 4200, 288), (6, 600, 600, 36),
                                       (1, 7200, 7200, 1)):
            out = self.answer([r], [], hours=hours, period=period)
            self.assertEqual((out["step"], out["n"], len(out["cards"][0]["util"])), (step, n, n), (hours, period))
            self.assertLessEqual(out["n"], 288)
            self.assertTrue(0 <= out["from"] + out["n"] * out["step"] - NOW <= out["step"])
            self.assertEqual(out["from"] % out["step"], 0)
        # With many nodes a card has its turn every second round only.
        out = self.answer([r], [sample(r, m, 9) for m in range(-60, 0, 10)])
        self.assertEqual((out["step"], out["n"]), (600, 6))
        # Rounds that take a fraction of a second longer do not double it.
        self.assertEqual(self.answer([r], [sample(r, m * 5.005, 9) for m in range(-12, 0)])["step"], 300)

    def test_against_the_definition(self):
        rnd = random.Random(6)
        for hours in (1, 6, 30):
            runs = [r for r in random_runs(hours, n=60, days=2) if r.user == ME and r.gpus]
            samples = [sample(r, m, rnd.randrange(101), rnd.randrange(101), g) for r in runs for g in range(r.gpus)
                       for m in range(-hours * 60, 0, 5) if holds(r, NOW + m * MIN) and rnd.random() < .7]
            out, by = self.answer(runs, samples, hours=hours, ended=True), {}
            for t, node, gpu, _, util, mem, _, _ in samples:
                k = "%s#%d" % (node, gpu), (t - out["from"]) // out["step"]
                by.setdefault(k, []).append((util, mem))
            self.assertGreater(len(out["cards"]), 5)
            for card in out["cards"]:
                for i, util in enumerate(card["util"]):
                    some = by.get((card["key"], i))
                    if some:
                        self.assertEqual(util, round(sum(u for u, _ in some) / float(len(some)), 1))
                        self.assertEqual(card["mem"][i], round(sum(m for _, m in some) / float(len(some)), 1))
                    elif util is not None:
                        # It repeats the one before: the card was seen less than 7.5 minutes earlier.
                        self.assertEqual(util, card["util"][i - 1])
                        self.assertIn((card["key"], i - 1), by)


class HistoryTests(unittest.TestCase):
    def test_a_run(self):
        r = run("x", -100, -90, gpus=2)
        job = dict(r._asdict(), user=ME)
        samples = [sample(r, -20, 5), sample(r, -10, None, mem=7), sample(r, -20, 6, gpu=1)]
        events = [{"t": NOW - 90 * MIN, "job": "x", "title": "任务开始运行"}, {"t": NOW - 90 * MIN, "job": "y"},
                  {"t": NOW - 200 * MIN, "job": "x"}, {"t": NOW - 5 * MIN, "job": None}]
        out = a.history_answer(job, samples, events, [r], grouper([r]), ME)
        self.assertEqual((out["job"]["project"], out["job"]["mine"], out["job"]["name"]), ("agent", True, "x"))
        self.assertEqual(pick(out["cards"], "worker", "gpu", "points"), [
            ("w0", 0, [[NOW - 1200, 5, 50, 60, 500], [NOW - 600, None, 7, 60, 500]]),
            ("w0", 1, [[NOW - 1200, 6, 50, 60, 500]])])
        self.assertEqual(out["events"], events[:1])

    def test_a_name_that_was_used_again(self):
        first, again = run("x", -100, -90, -50), run("x", -40, -30)._replace(key="x:u2", uid="u2")
        # The clock of the platform may be a little ahead: an event half a minute before the request is about it.
        events = [{"t": NOW + m * MIN, "job": "x"} for m in (-20, -30, -40, -50, -90, -100.5)]

        def at(r):
            out = a.history_answer(dict(r._asdict()), [], events, [first, again], grouper(), ME)
            return [(e["t"] - NOW) / MIN for e in out["events"]]
        self.assertEqual((at(first), at(again)), ([-50, -90, -100.5], [-20, -30, -40]))

    def test_siblings(self):
        same = [run("s%02d" % i, -500 + i, -400, -300, label="rm-7") for i in range(25)]
        others = [run("o", -9, label="rm-70"), run("yours", -9, label="rm-7", user=YOU), run("rm-7", -8, label="")]
        out = a.history_answer(dict(same[0]._asdict()), [], [], same + others, grouper(), ME)["siblings"]
        rows = [dict(zip(out["fields"], row)) for row in out["rows"]]
        self.assertEqual([row["name"] for row in rows], ["rm-7"] + ["s%02d" % i for i in range(24, 5, -1)])
        self.assertEqual(out["fields"], ["key", "name", "display_name", "project", "cluster", "quota", "gpus", "mig",
                                         "created", "started", "ended", "phase", "reclaimed"])
        self.assertEqual((rows[1]["project"], rows[1]["reclaimed"], rows[1]["ended"]), ("rm", True, NOW - 300 * 60))

    def test_what_others_lost_at_the_same_time(self):
        """The same figure as in the table of runs."""
        r, others = run("x", -100, -90, -50), [run("o%d" % i, -100, -90, -48, user=YOU, gpus=2) for i in range(3)]

        def near(some, known=NOW - 9 * DAY, job=r, me=ME):
            return a.history_answer(dict(job._asdict()), [], [], [job], grouper(), me, NOW, some, known)["job"]["near"]
        self.assertEqual((near(others), near([]), near(others, None)), (6, 0, None))
        table = a.runs_answer([r] + others, grouper(), NOW, 2, "mine", ME, True, NOW - 9 * DAY)
        self.assertEqual([row[table["fields"].index("near")] for row in table["rows"]], [6])
        self.assertIsNone(near(others, job=run("x", -100, -90)))
        self.assertIsNone(near(others, me=YOU))

    def test_somebody_else(self):
        r = run("x", -100, -90, user=YOU)
        out = a.history_answer(dict(r._asdict()), [], [], [r], grouper(), ME)
        self.assertEqual((out["job"]["project"], out["job"]["mine"], len(out["siblings"]["rows"])), (None, False, 1))
        self.assertIsNone(out["siblings"]["rows"][0][out["siblings"]["fields"].index("project")])

    def test_a_long_history_is_thinned(self):
        r = run("x", -9000, -8000)
        samples = [sample(r, -4000 + i, i % 2 * 100) for i in range(1201)]
        points = a.history_answer(dict(r._asdict()), samples, [], [], grouper(), ME)["cards"][0]["points"]
        self.assertEqual((len(points), points[0]), (401, [NOW - 3999 * 60, 33.3, 50, 60, 500]))
        self.assertEqual(points[-1][:2], [NOW - 2800 * 60, 0])  # what is left over: a single one


class UsageDaysTests(unittest.TestCase):
    noon = local(2026, 12, 7, 12)

    def at(self, days, hours=0):
        """Minutes from NOW of a time of day, ``days`` before that of ``noon``."""
        return (self.noon - days * DAY + (hours - 12) * HOUR - NOW) / MIN

    def rows(self, runs, days=2, samples=(), now=None):
        out = a.usage_days(runs, samples, now or self.noon, days, grouper(runs))
        return {(r["day"], r["project"]): r for r in out}

    def test_cut_at_midnight(self):
        # From 22:00 to 03:00, two GPUs.
        rows = self.rows([run("x", self.at(1, 20), self.at(1, 22), self.at(0, 3), gpus=2)])
        some = [rows["2026-12-06", "agent"], rows["2026-12-07", "agent"]]
        self.assertEqual(pick(some, "gpu_hours", "spot_hours", "reserved_hours"), [(4, 4, 0), (6, 6, 0)])
        self.assertEqual(pick(some, "runs", "reclaimed", "failed", "peak_gpus"), [(1, 0, 0, 2), (0, 1, 0, 2)])
        self.assertEqual(rows["2026-12-07", ""], dict(some[1], project="", name=""))

    def test_ends_at_midnight(self):
        rows = self.rows([run("x", self.at(1, 20), self.at(1, 23), self.at(0, 0), phase="succeeded")])
        # The end belongs to the new day, the GPU does not.
        self.assertEqual(pick([rows["2026-12-06", ""], rows["2026-12-07", ""]], "gpu_hours", "finished", "peak_gpus"),
                         [(1, 0, 1), (0, 1, 0)])

    def test_starts_at_midnight(self):
        rows = self.rows([run("x", self.at(1, 20), self.at(0, 0), self.at(0, 1))])
        self.assertEqual(pick([rows["2026-12-06", ""], rows["2026-12-07", ""]], "gpu_hours", "runs", "peak_gpus"),
                         [(0, 0, 0), (1, 1, 1)])
        self.assertNotIn(("2026-12-06", "agent"), rows)

    def test_the_first_midnight_of_all(self):
        rows = self.rows([run("x", self.at(2, 20), self.at(1, 0), self.at(1, 1)),
                          run("y", self.at(2, 20), self.at(2, 21), self.at(1, 0), phase="succeeded")])
        self.assertEqual(pick([rows["2026-12-06", ""]], "gpu_hours", "runs", "reclaimed", "finished"), [(1, 1, 1, 1)])

    def test_a_quota_nobody_knows(self):
        r = self.rows([run("x", self.at(0, 1), self.at(0, 2), self.at(0, 4), quota="UNKNOWN")])["2026-12-07", ""]
        self.assertEqual((r["gpu_hours"], r["spot_hours"], r["reserved_hours"]), (2, 0, 0))

    def test_what_a_run_ends_as(self):
        runs = [run(p + q, self.at(0, 1), self.at(0, 2), self.at(0, 3), phase=p, quota=q)
                for p in ("succeeded", "failed", "stopped", "deleted") for q in ("SPOT", "RESERVED")]
        runs += [run("never", self.at(0, 1), None, self.at(0, 2), phase="failed"), run("queued", self.at(0, 1)),
                 run("later", self.at(0, 1), self.at(0, 13), self.at(0, 14))]
        r, ends = [self.rows(runs)["2026-12-07", ""]], ("finished", "failed", "never_started", "reclaimed", "stopped")
        self.assertEqual(pick(r, "runs", *ends), [(8, 2, 2, 1, 1, 4)])
        self.assertEqual(pick(r, "gpu_hours", "spot_hours", "reserved_hours", "peak_gpus"), [(8, 4, 4, 8)])
        # What was given up in the queue was stopped, and so was what ended nobody knows how. None of them started here.
        runs = [run(p, self.at(1, 1), None, self.at(0, 2), phase=p) for p in ("stopped", "deleted", "unknown")]
        runs += [run("n%d" % i, self.at(1, 1), None, self.at(0, 2), phase="failed", quota=q)
                 for i, q in enumerate(("SPOT", "RESERVED"))]
        r = [self.rows(runs)["2026-12-07", ""]]
        self.assertEqual(pick(r, "runs", *ends), [(0, 0, 2, 2, 0, 3)])

    def test_the_most_at_once(self):
        # One ends in the moment the next begins: never two.
        runs = [run("x", self.at(0, 1), self.at(0, 2), self.at(0, 3), gpus=3),
                run("y", self.at(0, 1), self.at(0, 3), self.at(0, 4), gpus=2),
                run("z", self.at(0, 1), self.at(0, 3.5), self.at(0, 4), label="rm-1")]
        rows = self.rows(runs)
        self.assertEqual([rows["2026-12-07", p]["peak_gpus"] for p in ("", "agent", "rm")], [3, 3, 1])

    def test_measured_hours(self):
        x = run("x", self.at(0, 1), self.at(0, 2), self.at(0, 6))
        y = run("y", self.at(0, 1), self.at(0, 2), self.at(0, 3), gpus=2)
        short = run("short", self.at(0, 1), self.at(0, 2), self.at(0, 4))
        rm = run("rm", self.at(0, 1), self.at(0, 2), self.at(0, 12), label="rm-1")
        samples = [sample(x, self.at(0, 3), 50), sample(x, self.at(0, 4), 100), sample(x, self.at(0, 5), None),
                   sample(y, self.at(0, 2.5), 0), sample(y, self.at(0, 2.5), 30, gpu=1), sample(x, self.at(1, 3), 1)]
        rows = self.rows([x, y, short, rm], samples=samples)
        # x: 4 h at 75 %, y: 2 h at 15 %: 3.3 of 6 h. The 2 h of the short one count like them: 3.3 / 6 * 8.
        self.assertEqual(rows["2026-12-07", "agent"]["util_hours"], 4.4)
        # Nothing of rm was measured. All of mine: 55 % of 18 h, not 4.4 of 18.
        self.assertIsNone(rows["2026-12-07", "rm"]["util_hours"])
        self.assertEqual(rows["2026-12-07", ""]["util_hours"], 9.9)
        self.assertIsNone(rows["2026-12-06", ""]["util_hours"])
        # One hour of rm at full load speaks for its eleven, and the total is the sum of the projects.
        full = run("full", self.at(0, 1), self.at(0, 2), self.at(0, 3), label="rm-1")
        rows = self.rows([x, y, short, rm, full], samples=samples[:5] + [sample(full, self.at(0, 2.5), 100)])
        self.assertEqual([rows["2026-12-07", p]["util_hours"] for p in ("agent", "rm", "")], [4.4, 11, 15.4])

    def test_the_day_of_each_sample(self):
        # Two hours at 40 %, two at 80 %: a sample of midnight belongs to the new day, one of tomorrow to none.
        x = run("x", self.at(1, 20), self.at(1, 22), self.at(0, 2))
        samples = [sample(x, self.at(1, 23), 40), sample(x, self.at(0, 0), 80), sample(x, self.at(-1, 1), 7)]
        rows = self.rows([x], samples=samples)
        self.assertEqual([rows[d, ""]["util_hours"] for d in ("2026-12-06", "2026-12-07")], [.8, 1.6])

    def test_a_day_without_runs(self):
        out = a.usage_days([], (), self.noon, 2, grouper())
        self.assertEqual(pick(out, "day", "project"), [("2026-12-06", ""), ("2026-12-07", "")])
        self.assertEqual(out[0], {"day": "2026-12-06", "project": "", "name": "", "gpu_hours": 0, "spot_hours": 0,
                                  "reserved_hours": 0, "util_hours": None, "runs": 0, "finished": 0, "failed": 0,
                                  "never_started": 0, "reclaimed": 0, "stopped": 0, "peak_gpus": 0})

    def test_the_clocks_change(self):
        for day, hours in (((2026, 3, 29), 23), ((2026, 10, 25), 25)):
            with zone(LONDON):
                noon = local(*day, hour=12) + DAY
                r = run("x", (noon - NOW) / MIN - 3 * 1440, (noon - NOW) / MIN - 3 * 1440)
                rows = a.usage_days([r], (), noon, 3, grouper())
                self.assertEqual([x["gpu_hours"] for x in rows if not x["project"]], [24, hours, 12])

    def test_against_every_minute(self):
        for seed in range(5):
            runs = [r for r in random_runs(seed) if r.user == ME]
            project = a._grouped(grouper(runs))
            for now in (NOW, NOW - 26 * HOUR):
                edges = [a.day_start(now, i) for i in (-2, -1, 0, 1)]
                rows = self.rows(runs, 3, now=now)
                for lo, hi in zip(edges, edges[1:]):
                    for pid in ("", "agent", "rm", "eval", "other"):
                        want = self.counted([r for r in runs if pid in ("", project(r))], lo, hi, now)
                        row = rows.get((a.day_name(lo), pid))
                        if row is None and now > lo:  # at midnight sharp, today has no hours yet
                            self.assertFalse(any(want.values()))
                        for k in want if row else ():
                            self.assertAlmostEqual(row[k], want[k], delta=.006, msg=(seed, a.day_name(lo), pid, k))

    def counted(self, runs, lo, hi, now):
        """One row, minute by minute."""
        minutes = [lo + k * MIN for k in range(int((min(hi, now) - lo) // MIN))]
        spot = [sum(r.gpus for r in runs if r.quota == "SPOT" and holds(r, t)) for t in minutes]
        other = [sum(r.gpus for r in runs if r.quota != "SPOT" and holds(r, t)) for t in minutes]
        if now < hi:  # what starts this very moment is in use, though it has no minute yet
            spot.append(sum(r.gpus for r in runs if r.quota == "SPOT" and holds(r, now)))
            other.append(sum(r.gpus for r in runs if r.quota != "SPOT" and holds(r, now)))
        ends = [r for r in runs if lo <= end_of(r) < hi and end_of(r) <= now]
        return {"gpu_hours": sum(spot[:len(minutes)] + other[:len(minutes)]) / 60.0,
                "spot_hours": sum(spot[:len(minutes)]) / 60.0, "reserved_hours": sum(other[:len(minutes)]) / 60.0,
                "peak_gpus": max(x + y for x, y in zip(spot, other)),
                "runs": sum(r.started is not None and lo <= r.started < hi and r.started <= now for r in runs),
                "finished": sum(r.phase == "succeeded" for r in ends), "reclaimed": sum(map(taken_back, ends)),
                "failed": sum(r.phase == "failed" and not taken_back(r) for r in ends),
                "never_started": sum(r.phase == "failed" and r.started is None for r in ends),
                "stopped": sum(r.phase in ("stopped", "deleted", "unknown") for r in ends)}


class KnownUseTests(unittest.TestCase):
    """What is stored of a day once its samples are gone, or were never taken for each card."""

    def row(self, project="agent", hours=10.0, util=None, day="2026-12-06"):
        return {"day": day, "project": project, "gpu_hours": hours, "util_hours": util}

    def known(self, rows, stored=(), trend=()):
        return [r["util_hours"] for r in a.with_known_use(rows, stored, trend)]

    def test_what_was_measured_stays(self):
        stored = [self.row(util=5.0), self.row("rm", util=9.0), self.row(day="2026-12-05", util=1.0)]
        # The day has grown by two hours since; nothing is known about the third project.
        self.assertEqual(self.known([self.row(hours=12.0), self.row("rm", util=2.0), self.row("eval")], stored),
                         [6, 2, None])
        self.assertEqual(self.known([self.row()], [self.row(hours=0.0, util=0.0)]), [None])
        self.assertEqual(self.known([self.row(hours=0.0)], stored), [0])

    def test_the_averages_of_older_versions(self):
        day = local(2026, 12, 6)
        trend = [{"t": day, "util": 80.0, "gpus": 10}, {"t": day + DAY - 1, "util": 20.0, "gpus": 30},
                 {"t": day + HOUR, "util": None, "gpus": 5}, {"t": day - 1, "util": 1.0, "gpus": 99}]
        # A card counts as often as it was seen: (800 + 600) / 40. They speak for all projects together.
        self.assertEqual(self.known([self.row(""), self.row(), self.row("", day="2026-12-08")], (), trend),
                         [3.5, None, None])
        # The samples of the cards say more.
        self.assertEqual(self.known([self.row("")], [self.row("", util=6.0)], trend), [6])

    def test_nothing_else_changes(self):
        rows = [dict(self.row(), runs=3)]
        self.assertEqual(a.with_known_use(rows, [], []), rows)
        a.with_known_use(rows, [self.row(util=5.0)], [])
        self.assertIsNone(rows[0]["util_hours"])


class UsageTests(unittest.TestCase):
    noon = local(2026, 12, 7, 12)
    start = local(2026, 12, 7)
    at = UsageDaysTests.at

    def stored(self, day, hours, project="agent", util=None):
        row = {"day": day, "gpu_hours": hours, "spot_hours": hours, "reserved_hours": 0.0, "util_hours": util,
               "runs": 4, "finished": 2, "failed": 0, "never_started": 0, "reclaimed": 2, "stopped": 1, "peak_gpus": 3}
        return [dict(row, project="", name=""), dict(row, project=project, name="旧名字")]

    def answer(self, runs, stored=(), days=3, covered=None, since=None, now=None, **which):
        now = now or self.noon
        span = a.span_of(now, **(which or {"days": days}))
        since = a.usage_since(now, span, 14) if since is None else since
        return a.usage_answer(runs, list(stored), grouper(runs), now, span, since, covered)

    def hours(self, out):
        return out["totals"]["gpu_hours"], out["previous"]["gpu_hours"]

    def test_days_before_the_panel_knew_are_null(self):
        r = run("x", self.at(9), self.at(9))  # one GPU for nine days
        # It has known everything since the 6th at 18:00. That day is not known in full.
        out = self.answer([r], covered=self.start - 6 * HOUR)
        self.assertEqual(pick(out["daily"], "day", "gpu_hours"),
                         [("2026-12-05", None), ("2026-12-06", None), ("2026-12-07", 12)])
        self.assertEqual(pick(out["daily"], "runs", "by_project", "util_by_project"),
                         [(None, {}, {}), (None, {}, {}), (0, {"agent": 12}, {})])
        self.assertEqual((self.hours(out), out["today"]), ((12, None), "2026-12-07"))
        self.assertEqual(out["hours"], {"t0": self.start, "step": 3600,
                                        "groups": [{"id": "agent", "values": [1] * 12}]})
        # From the midnight before, it is.
        out = self.answer([r], covered=self.start - DAY)
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [None, 24, 12])
        out = self.answer([r], covered=self.start - DAY + 1)
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [None, None, 12])

    def test_today_counts_however_short(self):
        r = run("x", self.at(9), self.at(9))
        out = self.answer([r], covered=self.noon - 60)
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [None, None, 12])

    def test_nothing_known(self):
        out = self.answer([], covered=None)
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [None] * 3)
        self.assertEqual((self.hours(out), out["totals"]["by_project"], out["coverage_from"]), ((None, None), {}, None))
        self.assertEqual((out["hours"], out["projects"]), ({"t0": None, "step": 3600, "groups": []}, []))

    def test_an_idle_day_is_zero(self):
        out = self.answer([], covered=0)
        self.assertEqual(pick(out["daily"], "gpu_hours", "runs", "peak_gpus", "util_hours"), [(0, 0, 0, None)] * 3)
        self.assertEqual(self.hours(out), (0, None))

    def test_old_days_come_from_the_table(self):
        r = run("x", self.at(1, 6), self.at(1, 12), self.at(1, 14))
        stored = self.stored("2026-12-05", 10.0, "gone", util=5.0) + self.stored("2026-12-06", 99.0)
        out = self.answer([r], stored, covered=self.start - DAY, since=self.start - DAY)
        # The stored row of a day that the runs cover does not count: they know better.
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [10, 2, 0])
        self.assertEqual([d["util_by_project"] for d in out["daily"]], [{"gone": 5}, {}, {}])
        self.assertEqual(pick(out["projects"], "id", "name", "slot", "gpu_hours"),
                         [("agent", "Agent RL", 0, 2), ("gone", "旧名字", None, 10)])
        t = out["totals"]
        self.assertEqual((t["gpu_hours"], t["by_project"]), (12, {"agent": 2, "gone": 10}))
        self.assertEqual((t["runs"], t["reclaimed"], t["peak_gpus"]), (5, 3, 3))
        # Only the day that was measured says how well the GPUs were used.
        self.assertEqual((t["util_hours"], t["util_pct"]), (5, 50))
        # Without coverage it is all there is.
        out = self.answer([], stored, covered=None)
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [10, 99, None])
        # The rules no longer know the project: it keeps its last name.
        out = self.answer([], stored + [dict(stored[1], day="2026-12-06", name="新名字")], covered=None)
        self.assertEqual(pick(out["projects"], "id", "name", "gpu_hours"),
                         [("agent", "Agent RL", 99), ("gone", "新名字", 20)])
        # A day without its total is not known.
        out = self.answer([], stored[:2] + stored[3:], covered=None)
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [10, None, None])

    def test_measured_hours_come_from_the_table(self):
        r = run("x", self.at(0, 1), self.at(0, 2))
        # Written at 08:00, when it had run for six hours at half its strength.
        out = self.answer([r], self.stored("2026-12-07", 6.0, util=3.0), covered=0, days=1)
        self.assertEqual(pick([out["totals"]], "gpu_hours", "util_hours", "util_pct"), [(10, 5, 50)])

    def test_the_utilisation_is_not_rounded_yet(self):
        """Who prints it rounds it: 72.46 is 72 %, but 72.5 would be 73 %."""
        row = dict(dict.fromkeys(a.USAGE_SUMS, 0), gpu_hours=1000.0, util_hours=724.6, peak_gpus=1)
        out = a._sum_usage([row])
        self.assertEqual((out["util_pct"], a.num_text(out["util_pct"])), (72.46, "72"))

    def test_the_projects_make_up_the_total(self):
        """Since the table was written one project went on and the other did not."""
        runs = [run("x", self.at(0, 2), self.at(0, 2)), run("y", self.at(0, 2), self.at(0, 2), self.at(0, 6), label="rm-1")]
        agent, rm = self.stored("2026-12-07", 4.0, util=3.0), self.stored("2026-12-07", 4.0, "rm", util=1.0)
        total = dict(agent[0], gpu_hours=8.0, util_hours=4.0)
        day = self.answer(runs, [total, agent[1], rm[1]], covered=0, days=1)["daily"][0]
        self.assertEqual((day["by_project"], day["util_by_project"]), ({"agent": 10, "rm": 4}, {"agent": 7.5, "rm": 1}))
        self.assertEqual((day["gpu_hours"], day["util_hours"]), (14, 8.5))
        # What was not measured counts like the rest.
        runs.append(run("z", self.at(0, 2), self.at(0, 2), self.at(0, 4), label="eval-1"))
        day = self.answer(runs, [total, agent[1], rm[1]], covered=0, days=1)["daily"][0]
        self.assertEqual((day["gpu_hours"], day["util_hours"]), (16, 9.71))

    def test_the_period_before_ends_at_this_time_of_day(self):
        r = run("x", self.at(30), self.at(30))
        out = self.answer([r], days=3, covered=0)
        self.assertEqual(self.hours(out), (60, None))
        # Two of the days before come from the table, the third up to noon from the runs.
        stored = self.stored("2026-12-02", 20.0) + self.stored("2026-12-03", 24.0) + self.stored("2026-12-04", 77.0)
        out = self.answer([r], stored, days=3, covered=0)
        self.assertEqual((out["previous"]["gpu_hours"], out["previous"]["runs"]), (56, 8))
        self.assertEqual(set(out["previous"]) - set(out["totals"]), {"whole_gpu_hours"})
        # Whoever adds up these three days on the page finds the whole of the last.
        self.assertEqual(out["previous"]["whole_gpu_hours"], 20 + 24 + 24)
        # All three from the table: half of the last.
        out = self.answer([r], stored, days=3, covered=0, since=self.start - 2 * DAY)
        self.assertEqual((out["previous"]["gpu_hours"], out["previous"]["runs"]), (20 + 24 + 38.5, 10))
        self.assertEqual(out["previous"]["whole_gpu_hours"], 20 + 24 + 77)
        # One day missing: no comparison.
        out = self.answer([r], stored[2:], days=3, covered=0)
        self.assertEqual(pick([out["previous"]], "gpu_hours", "whole_gpu_hours", "stopped"), [(None, None, None)])

    def test_one_day(self):
        r = run("x", self.at(30), self.at(30))
        out = self.answer([r], days=1, covered=0)
        self.assertEqual((len(out["daily"]), self.hours(out)), (1, (12, 12)))
        self.assertEqual(pick([out], "days", "from", "to", "now", "today"),
                         [(1, self.start, self.noon, self.noon, "2026-12-07")])

    def test_days_stored_before_all_ends_were_counted(self):
        """How many were stopped on them nobody knows: a sum with them in it would be too small."""
        old = [dict(r, never_started=None, stopped=None) for r in self.stored("2026-12-05", 10.0)]
        r = run("x", self.at(0, 1), self.at(0, 2), self.at(0, 3), phase="stopped")
        out = self.answer([r], old + self.stored("2026-12-06", 10.0), covered=self.start)
        ends = "stopped", "never_started", "finished"
        self.assertEqual(pick(out["daily"], *ends), [(None, None, 2), (1, 0, 2), (1, 0, 0)])
        self.assertEqual(pick([out["totals"]] + out["projects"], *ends), [(None, None, 4)] * 2)
        out = self.answer([r], old + self.stored("2026-12-06", 10.0), covered=self.start, days=2)
        self.assertEqual(pick([out["totals"], out["previous"]], "stopped", "finished"), [(2, 2), (None, None)])
        # Rows of a version that does not know the columns do not have them at all.
        bare = [{k: v for k, v in r.items() if k not in ("never_started", "stopped")} for r in old]
        whole = self.stored("2026-12-06", 10.0)
        self.assertEqual(*(self.answer([r], some + whole, covered=self.start) for some in (bare, old)))
        # Half of a day for the comparison: what is not known stays so.
        out = self.answer([r], bare + whole, covered=self.start, days=1, now=self.noon - DAY, since=self.start - DAY)
        self.assertEqual(pick([out["previous"]], *ends), [(None, None, 1)])

    def test_a_month_that_is_over(self):
        """The calendar month, whatever day it is today, against the whole of the one before."""
        stored = [r for month, days, hours in ((10, 31, 10.0), (11, 30, 20.0)) for d in range(1, days + 1)
                  for r in self.stored("2026-%02d-%02d" % (month, d), hours, util=hours / 2)]
        r = run("x", self.at(9), self.at(9))
        out = self.answer([r], stored, covered=self.start - 9 * DAY, month="2026-11")
        self.assertEqual([d["day"] for d in out["daily"]], ["2026-11-%02d" % d for d in range(1, 31)])
        # The last three days are known from the runs.
        self.assertEqual([d["gpu_hours"] for d in out["daily"][-4:]], [20, 24, 24, 24])
        self.assertEqual(self.hours(out), (27 * 20 + 3 * 24, 310))
        self.assertEqual((out["previous"]["whole_gpu_hours"], out["today"], out["days"]), (310, None, 30))
        self.assertEqual((out["from"], out["to"], out["now"]), (local(2026, 11, 1), local(2026, 12, 1) - 1, self.noon))
        # The hours end with the month, too.
        self.assertEqual(out["hours"], {"t0": local(2026, 11, 28), "step": 3600, "groups": [
            {"id": "agent", "values": [1] * 72}]})
        # The month so far: seven days up to noon, and those of the one before up to the same day and time.
        out = self.answer([r], stored, covered=self.start - 9 * DAY, month="2026-12")
        self.assertEqual((self.hours(out), out["previous"]["whole_gpu_hours"]), ((6 * 24 + 12, 6 * 20 + 10), 612))
        self.assertEqual((out["today"], out["to"]), ("2026-12-07", self.noon))

    def test_two_dates(self):
        """A week from Monday to Sunday."""
        stored = [r for d in range(16, 31) for r in self.stored("2026-11-%d" % d, 10.0)]
        r = run("x", self.at(30), self.at(30), self.at(-1, 5), "running")
        out = self.answer([], stored, first="2026-11-23", last="2026-11-29")
        self.assertEqual((self.hours(out), out["previous"]["whole_gpu_hours"], out["days"]), ((70, 70), 70, 7))
        self.assertEqual((out["today"], out["from"], out["to"]), (None, local(2026, 11, 23), local(2026, 11, 30) - 1))
        self.assertEqual(out["hours"]["t0"], None)
        # The runs reach into these days, and as far as they do they know better.
        out = self.answer([r], stored, covered=0, first="2026-11-20", last="2026-11-26")
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [10] * 4 + [24] * 3)
        self.assertEqual((out["hours"]["t0"], len(out["hours"]["groups"][0]["values"])), (local(2026, 11, 24), 72))
        # Days that nobody knows are none, also when they are over.
        out = self.answer([r], stored, covered=self.start, first="2026-11-29", last="2026-12-02")
        self.assertEqual([d["gpu_hours"] for d in out["daily"]], [10, 10, None, None])

    def test_the_past_does_not_change(self):
        """What a finished span says does not depend on when it is asked for, as long as the runs are kept."""
        runs = [r for r in random_runs(9, n=300, days=20) if r.user == ME]
        stored = a.usage_days(runs, (), NOW - 6 * DAY, 14, grouper(runs))
        now, which = NOW - 6 * DAY, {"first": a.day_name(NOW - 12 * DAY), "last": a.day_name(NOW - 9 * DAY)}
        want = self.answer(runs, stored, covered=0, now=now, **which)
        self.assertGreater(want["previous"]["gpu_hours"], 0)
        for days in (1, 3, 9, 12):  # in the end the runs cover only the last of these days, and then none
            got = self.answer(runs, stored, covered=0, now=now + days * DAY, **which)
            self.assertEqual([(k, got[k]) for k in got if k not in ("now", "hours")],
                             [(k, want[k]) for k in want if k not in ("now", "hours")], days)
        self.assertEqual((want["hours"]["t0"], got["hours"]["t0"]), (want["from"], None))
        # It is what was told at its last moment.
        then = self.answer(runs, stored, covered=0, now=want["to"] + .9, days=4)
        self.assertEqual((then["daily"], then["totals"], then["hours"]), (want["daily"], want["totals"], want["hours"]))

    def test_the_last_hour_of_a_long_day(self):
        """The day on which summer time ends has 25 hours, and none before it has: it is compared with the whole
        of the day before."""
        with zone(LONDON):
            for hour, minute, today, before in ((22, 30, 23.5, 23.5), (23, 30, 24.5, 24), (23, 59, 24 + 59 / 60.0, 24)):
                now = local(2026, 10, 25, hour, minute)
                r = run("x", *[(local(2026, 8, 1) - NOW) / MIN] * 2)
                stored = [row for i in range(1, 30) for row in self.stored(a.day_name(a.day_start(now, -i)), 24.0)]
                for days in (1, 2, 7, 13):
                    out = self.answer([r], stored, days=days, covered=0, now=now)
                    self.assertEqual(self.hours(out), (round(24 * (days - 1) + today, 2), 24 * (days - 1) + before),
                                     (hour, minute, days))

    def test_hours_against_every_minute(self):
        for seed in range(6):
            runs = [r for r in random_runs(seed) if r.user == ME]
            project = a._grouped(grouper(runs))
            for now in (NOW, NOW - 17 * MIN):
                out = self.answer(runs, days=2, covered=0, now=now)["hours"]
                self.assertEqual((out["t0"], out["step"]), (a.day_start(now, -1), 3600))
                got = {g["id"]: g["values"] for g in out["groups"]}
                for pid in ("agent", "rm", "eval", "other"):
                    some = [r for r in runs if project(r) == pid]
                    want = [sum(minutes_held(r, t, min(t + HOUR, now)) for r in some)
                            for t in range(int(out["t0"]), int(math.ceil(now)), 3600)]
                    values = got.get(pid, [0] * len(want))
                    self.assertEqual(len(values), len(want))
                    for x, y in zip(values, want):
                        self.assertAlmostEqual(x, y, delta=.006)

    def test_where_the_hours_begin(self):
        # Up to 31 days of them, also for a longer period.
        r = run("x", self.at(60), self.at(60))
        for days, first in ((1, 0), (31, 30), (40, 30)):
            since = a.usage_since(self.noon, a.span_of(self.noon, days), 90)
            out = self.answer([r], days=days, covered=0, since=since)["hours"]
            self.assertEqual(out["t0"], self.start - first * DAY, days)
            self.assertEqual(out["groups"], [{"id": "agent", "values": [1] * (first * 24 + 12)}])
        # What ended in that very moment is not in it.
        r = run("x", self.at(2), self.at(2), self.at(0, 0))
        self.assertEqual(self.answer([r], days=1, covered=0)["hours"]["groups"], [])

    def test_the_parts_make_the_whole(self):
        runs = [r for r in random_runs(1) if r.user == ME]
        out = self.answer(runs, days=2, covered=0, now=NOW)
        total = out["totals"]["gpu_hours"]
        self.assertAlmostEqual(sum(d["gpu_hours"] for d in out["daily"]), total, delta=.05)
        self.assertAlmostEqual(sum(p["gpu_hours"] for p in out["projects"]), total, delta=.05)
        self.assertAlmostEqual(sum(out["totals"]["by_project"].values()), total, delta=.05)
        self.assertAlmostEqual(sum(sum(g["values"]) for g in out["hours"]["groups"]), total, delta=1)
        self.assertAlmostEqual(out["totals"]["spot_hours"] + out["totals"]["reserved_hours"], total, delta=.05)

    def test_how_far_back(self):
        now = self.noon

        def since(keep, **which):
            return a.usage_since(now, a.span_of(now, **which), keep)
        self.assertEqual(since(14, days=7), self.start - 7 * DAY)
        # The day 14 days ago has lost its first half already.
        self.assertEqual(since(14, days=14), self.start - 13 * DAY)
        self.assertEqual(a.usage_since(self.start, a.span_of(self.start, 14), 14), self.start - 14 * DAY)
        self.assertEqual(since(90, days=400), self.start - 31 * DAY)
        # Those of a month that is over: 31 days before its end, and the last day of the one before.
        self.assertEqual(since(90, month="2026-11"), local(2026, 10, 31))
        self.assertEqual(since(14, month="2026-11"), self.start - 13 * DAY)
        self.assertEqual(a.usage_first_day(a.span_of(now, 7)), "2026-11-24")
        self.assertEqual(a.usage_first_day(a.span_of(now, month="2026-11")), "2026-10-01")
        self.assertEqual(a.usage_first_day(a.span_of(now, first="2026-11-30", last="2026-12-06")), "2026-11-23")
        self.assertEqual(a.covered_days(now, None, 14), 0)
        self.assertEqual(a.covered_days(now, self.start + 60, 14), 0)
        self.assertEqual(a.covered_days(now, self.start, 14), 1)
        self.assertEqual(a.covered_days(now, self.start - DAY, 14), 2)
        self.assertEqual(a.covered_days(now, 0, 14), 14)

    def test_what_is_stored_reads_the_same(self):
        """What the hourly write puts into usage_daily gives the same answer as the runs."""
        runs = [r for r in random_runs(5, days=4) if r.user == ME]
        rows = a.usage_days(runs, (), NOW, 4, grouper(runs))
        fresh = self.answer(runs, days=4, covered=0, now=NOW)
        stored = self.answer([], rows, days=4, covered=None, now=NOW)
        self.assertEqual(fresh["daily"], stored["daily"])
        self.assertEqual(fresh["totals"], stored["totals"])


class TextTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual([a.num_text(x, d) for x, d in ((1234.56, 0), (1234.56, 1), (12.0, 1), (0, 1), (None, 1))],
                         ["1,235", "1,234.6", "12", "0", "—"])
        self.assertEqual([a.hours_text(x) for x in (0, 3.25, 99.94, 100, 1234.5, None)],
                         ["0", "3.3", "100", "100", "1,235", "—"])
        # As the page rounds them: a half goes up, and from ten hours on there is no decimal.
        self.assertEqual([a.hours_text(x) for x in (.04, 9.94, 9.97, 10.4, 2.5, 12.5)], ["0", "9.9", "10", "10", "2.5", "13"])

    def test_lengths_of_time(self):
        for minutes, text in ((0, "不到 1 分钟"), (1, "1 分钟"), (59.4, "59 分钟"), (59.6, "1 小时"), (90, "1.5 小时"),
                              (595, "9.9 小时"), (600, "10 小时"), (47 * 60, "47 小时"), (47.6 * 60, "2 天"),
                              (84 * 60, "3.5 天"), (20000, "14 天"), (None, "—")):
            self.assertEqual(a.span_text(minutes), text, minutes)

    def test_change(self):
        self.assertEqual([a.change_pct(*x) for x in ((120, 100), (5, 0), (5, None), (None, 5))], [20, None, None, None])
        self.assertEqual([a._against(x, 100, "昨天") for x in (118, 82, 101, 100.4, 100)],
                         ["，比昨天的 100 多 18%", "，比昨天的 100 少 18%", "，比昨天的 100 多 1%", "，和昨天的 100 持平", "，和昨天的 100 持平"])
        self.assertEqual([a._against(*x) for x in ((5, 0, "昨天"), (5, None, "昨天"), (None, 5, "昨天"))], [""] * 3)

    def test_change_against_a_part_of_the_days(self):
        """Both figures are named when they are not the same: whoever adds up the days on the page finds the second."""
        self.assertEqual(a._against(13501, 14517, "前 7 天", 15853, "同一时刻"),
                         "，比前 7 天同一时刻的 14,517 少 7%，前 7 天总共 15,853")
        self.assertEqual(a._against(100, 100, "11 月", 250, "同期"), "，和 11 月同期的 100 持平，11 月总共 250")
        # Nothing ran after that time: one figure is enough.
        for whole in (14517.3, None):
            self.assertEqual(a._against(13501, 14517, "前 7 天", whole, "同一时刻"), "，比前 7 天的 14,517 少 7%")

    def test_months_and_days(self):
        now = local(2026, 12, 22, 10)
        self.assertEqual([a._month_text(m, now) for m in ("2026-12", "2026-11", "2026-02", "2026-01", "2025-12")],
                         ["12 月", "11 月", "2 月", "2026 年 1 月", "2025 年 12 月"])
        self.assertEqual(a._month_text("2026-12", local(2027, 1, 5)), "12 月")
        for first, last, text in (("2026-12-14", "2026-12-20", "12-14 至 12-20"), ("2026-12-14", "2026-12-14", "12-14"),
                                  ("2025-12-29", "2026-01-04", "2025-12-29 至 2026-01-04"),
                                  ("2025-12-01", "2025-12-01", "2025-12-01")):
            self.assertEqual(a._days_text(first, last, now), text)


class ReportTests(unittest.TestCase):
    noon = local(2026, 12, 7, 12)
    at = UsageDaysTests.at
    KEPT = "没被收回的比例里，跑完和停掉的只算到结束那一刻。"

    def report(self, runs, stored=(), days=2, covered=0, now=None, **which):
        now = now or self.noon
        span = a.span_of(now, **(which or {"days": days}))
        mine, since = [r for r in runs if r.user == ME], a.usage_since(now, span, 14)
        hours = a.report_hours(now, span, 14)
        usage = a.usage_answer(mine, list(stored), grouper(mine), now, span, since, covered)
        spot = a.spot_answer(runs, grouper(mine), span.end, hours, ME) if hours else None
        return a.report_answer(usage, spot, span, covered)

    def lines(self, runs, *args, **kw):
        return self.report(runs, *args, **kw)["markdown"].split("\n")

    def test_a_report(self):
        runs = [run("x", self.at(3, 0), self.at(3, 0), self.at(1, 12), gpus=2),
                run("y", self.at(1, 0), self.at(1, 1), self.at(1, 11), label="rm-1", phase="succeeded"),
                run("s", self.at(1, 0), None, self.at(1, 11), phase="stopped")]
        runs += [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3) + i / 10.0, user=YOU) for i in range(9)]
        out = self.report(runs)
        self.assertEqual(out["markdown"], """# 算力小结：12-06 至 12-07

- 用了 34 卡时。闲时 34，标准 0。
- 开跑 1 个，跑完 1 个，被收回 1 个，停掉 1 个，失败 0 个。最多同时用 3 张卡。

## 按项目

| 项目 | 卡时 | 平均利用率 | 没用上 | 跑完 | 被收回 | 停掉 | 失败 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Agent RL | 24 | — | — | 0 | 1 | 1 | 0 |
| 奖励模型 | 10 | — | — | 1 | 0 | 0 | 0 |

## 回收潮

- 1 次，收回 9 张，没有我的。
- 最大的一次：12-07 03:00，gpu_cluster_a，9 张。

## 集群对比

所有人的闲时卡。没被收回的比例里，跑完和停掉的只算到结束那一刻。

| 集群 | 开跑张数 | 被收回张数 | 要 1 张的请求一般等 | 1 小时后没被收回 | 现在 |
|---|---:|---:|---:|---:|---:|
| gpu_cluster_a | 10 | 11 | 1 小时 | 91% | 说不准 |

平台不说明任务为什么失败。闲时任务开跑以后失败的都算被收回，其中可能有程序自己出错的。
""")
        # Ten started in these two days, too few to tell how long they last. Of the eleven of two weeks one was gone
        # after exactly an hour. That this is a guess is said once, at the end.
        self.assertEqual((out["days"], out["from"], out["to"]), (2, local(2026, 12, 6), self.noon))

    def test_the_words(self):
        """Short sentences, and one word for one thing."""
        wave = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3), user=(ME, YOU)[i % 2]) for i in range(9)]
        stored = UsageTests.stored(self, "2026-12-04", 13.0) + UsageTests.stored(self, "2026-12-05", 24.0, util=2.0)
        stored += UsageTests.stored(self, "2026-12-06", 24.0, util=2.0)
        never = [run("n", self.at(0, 1), None, self.at(0, 2), phase="failed", quota="RESERVED")]
        for kw in ({}, {"covered": self.noon - 30 * HOUR}, {"covered": None}, {"month": "2026-12"}, {"days": 1},
                   {"first": "2026-12-05", "last": "2026-12-06"}, {"month": "2026-11"}):
            text = self.report(wave + never, stored, **kw)["markdown"]
            for word in ("（", "）", "；", "你", "排队", "一轮", "多半", "预计", "有效卡时", "1 卡", "1 张卡一般", "- 利用率", "| 利用率", " 次，跑完", "还在", "上一个"):
                self.assertNotIn(word, text, kw)

    def test_whose_cards_a_wave_took(self):
        def said(whose):
            runs = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3), user=u) for i, u in enumerate(whose)]
            return next(x for x in self.lines(runs) if "收回" in x and x.startswith("- 1 次"))
        self.assertEqual(said([ME] * 5), "- 1 次，收回 5 张，全是我的。")
        self.assertEqual(said([YOU] * 5), "- 1 次，收回 5 张，没有我的。")
        self.assertEqual(said([YOU] * 5 + [ME] * 2), "- 1 次，收回 7 张，其中我的 2 张。")

    def test_what_failed_in_the_queue(self):
        runs = [run("f%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3), phase="failed", quota="RESERVED")
                for i in range(5)]
        never = [run("n%d" % i, self.at(0, 1), None, self.at(0, 2), phase="failed") for i in range(33)]
        self.assertIn("- 开跑 5 个，跑完 0 个，被收回 0 个，停掉 0 个，失败 38 个，其中 33 个没开跑。最多同时用 5 张卡。", self.lines(runs + never))
        self.assertIn("失败 5 个。", "".join(self.lines(runs)))
        self.assertIn("失败 33 个，都没开跑。", "".join(self.lines(never)))
        self.assertIn("失败 1 个，没开跑。", "".join(self.lines(never[:1])))
        # Days that were stored before the stopped ones were counted say nothing about them: not a word, no column.
        old = [dict(r, never_started=None, stopped=None) for r in UsageTests.stored(self, "2026-12-06", 24.0)]
        lines = self.lines(runs + never, old, covered=local(2026, 12, 7))
        self.assertIn("- 开跑 9 个，跑完 2 个，被收回 2 个，失败 38 个。最多同时用 5 张卡。", lines)
        self.assertIn("| 项目 | 卡时 | 平均利用率 | 没用上 | 跑完 | 被收回 | 失败 |", lines)

    def test_every_part_is_about_the_same_days(self):
        """The cards are taken back on the evening before the report begins, and once more on its first day."""
        def wave(name, day, hour):
            return [run("%s%d" % (name, i), self.at(day, hour - 2), self.at(day, hour - 1), self.at(day, hour) + i,
                        user=(ME, YOU)[i % 2]) for i in range(8)]
        runs = wave("x", 2, 23.75) + wave("y", 1, 1)
        lines = self.lines(runs)
        self.assertIn("- 开跑 4 个，跑完 0 个，被收回 4 个，停掉 0 个，失败 0 个。最多同时用 4 张卡。", lines)
        self.assertIn("- 1 次，收回 8 张，其中我的 4 张。", lines)
        self.assertIn("- 最大的一次：12-06 01:00，gpu_cluster_a，8 张。", lines)
        self.assertEqual([x.split(" | ")[1:3] for x in lines if x.startswith("| gpu_cluster_a")], [["8", "8"]])
        self.assertIn("所有人的闲时卡。%s" % self.KEPT, lines)
        self.assertIn("- 2 次，收回 16 张，其中我的 8 张。", self.lines(runs, days=3))

    def test_the_hours_of_a_report(self):
        for now, days, hours in ((self.noon, 1, 13), (self.noon + 1, 1, 13), (self.noon - 1, 1, 12), (self.noon, 7, 157),
                                 (local(2026, 12, 7), 1, 1), (local(2026, 12, 7), 2, 25), (self.noon, 14, 325),
                                 (self.noon, 15, 336), (self.noon, 400, 336)):
            self.assertEqual(a.report_hours(now, a.span_of(now, days), 14), hours, (now, days))
            if hours < 336:      # the first of the hours of the clock is the first of the first day
                first = a.hourly([], now, hours, A)[0][0]
                self.assertEqual(first, a.day_start(now, 1 - days))

    def test_the_hours_of_days_that_are_over(self):
        now = self.noon + 20 * MIN

        def hours(keep, **which):
            span = a.span_of(now, **which)
            n = a.report_hours(now, span, keep)
            return n, a.hourly([], span.end, n, A)[0][0] if n else None
        # They end at midnight, and begin with the first day as long as the runs go back so far.
        self.assertEqual(hours(14, first="2026-12-04", last="2026-12-05"), (48, local(2026, 12, 4)))
        self.assertEqual(hours(90, month="2026-11"), (720, local(2026, 11, 1)))
        # Runs are kept since the 23rd at 12:20: the first hour of which all of them are there.
        self.assertEqual(hours(14, month="2026-11"), (179, local(2026, 11, 23, 13)))
        self.assertEqual(hours(14, first="2026-11-17", last="2026-11-23"), (11, local(2026, 11, 23, 13)))
        self.assertEqual(hours(14, first="2026-11-16", last="2026-11-22"), (0, None))
        self.assertEqual(hours(14, month="2026-09"), (0, None))

    def test_large_numbers(self):
        # Two thousand runs of others, and two thousand of mine in a single wave.
        runs = [run("r%d" % i, self.at(1, 0), self.at(1, 1), self.at(1, 5), user=(ME, YOU)[i % 2]) for i in range(4000)]
        lines = self.lines(runs)
        for line in ("- 开跑 2,000 个，跑完 0 个，被收回 2,000 个，停掉 0 个，失败 0 个。最多同时用 2,000 张卡。",
                     "| Agent RL | 8,000 | — | — | 0 | 2,000 | 0 | 0 |", "- 1 次，收回 4,000 张，其中我的 2,000 张。",
                     "- 最大的一次：12-06 05:00，gpu_cluster_a，4,000 张。",
                     "| gpu_cluster_a | 4,000 | 4,000 | 1 小时 | 100% | 说不准 |"):
            self.assertIn(line, lines)

    def test_no_accounts(self):
        runs = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3), user=YOU, label="") for i in range(9)]
        text = self.report(runs + [run("pt-1", self.at(0, 1), self.at(0, 2), label="agent-secret-7")])["markdown"]
        for word in (ME, YOU, "secret", "pt-1", "!", "！"):
            self.assertNotIn(word, text)

    def test_against_the_period_before(self):
        r = run("x", self.at(30), self.at(30))
        stored = UsageTests.stored(self, "2026-12-04", 13.0) + UsageTests.stored(self, "2026-12-05", 24.0)
        # 36 h now; 13 h and half a day before.
        self.assertIn("- 用了 36 卡时，比前 2 天同一时刻的 25 多 44%，前 2 天总共 37。闲时 36，标准 0。", self.lines([r], stored))

    def test_a_month(self):
        stored = [r for month, days in ((10, 31), (11, 30)) for d in range(1, days + 1)
                  for r in UsageTests.stored(self, "2026-%02d-%02d" % (month, d), 10.0 * (month - 9))]
        r = run("x", self.at(6), self.at(6))
        # One that is over has its name and is compared with the whole one before.
        out = self.report([r], stored, month="2026-11", covered=local(2026, 12, 1))
        lines = out["markdown"].split("\n")
        self.assertEqual(lines[0], "# 算力小结：11 月")
        self.assertIn("- 用了 600 卡时，比 10 月的 310 多 94%。闲时 600，标准 0。", lines)
        self.assertEqual((out["days"], out["from"], out["to"]), (30, local(2026, 11, 1), local(2026, 12, 1) - 1))
        self.assertIn("- 每天都是 20 卡时。", lines)
        # One that is not has the days so far.
        lines = self.lines([r], stored, month="2026-12", covered=local(2026, 12, 1))
        self.assertEqual(lines[0], "# 算力小结：12-01 至 12-07")
        self.assertIn("- 用了 156 卡时，比 11 月同期的 130 多 20%，11 月总共 600。闲时 156，标准 0。", lines)
        # On the 31st the one before is over: it had 30 days only.
        now = local(2026, 12, 31, 12)
        lines = self.lines([r], stored, month="2026-12", covered=local(2026, 12, 1), now=now, days=None)
        self.assertIn("，比 11 月的 600 ", lines[2])

    def test_a_week(self):
        stored = [r for d in range(23, 31) for r in UsageTests.stored(self, "2026-11-%d" % d, 10.0)]
        r = run("x", self.at(6), self.at(6))
        out = self.report([r], stored, first="2026-11-30", last="2026-12-06", covered=local(2026, 12, 1))
        lines = out["markdown"].split("\n")
        self.assertEqual(lines[0], "# 算力小结：11-30 至 12-06")
        self.assertIn("- 用了 154 卡时，比前 7 天的 70 多 120%。闲时 154，标准 0。", lines)
        # All of its days are over, the last one too.
        self.assertIn("- 最多：12-01 周二，24 卡时。", lines)
        self.assertEqual((out["from"], out["to"]), (local(2026, 11, 30), local(2026, 12, 7) - 1))
        # A single day that is over.
        lines = self.lines([r], stored, first="2026-12-06", last="2026-12-06", covered=local(2026, 12, 1))
        self.assertEqual(lines[0], "# 算力小结：12-06")
        self.assertIn("- 用了 24 卡时，和前一天的 24 持平。闲时 24，标准 0。", lines)

    def test_the_clusters_of_days_that_are_over(self):
        """As they were then, and only as far as the runs go back; how a cluster is now does not belong there."""
        runs = [run("w%d" % i, self.at(5, 1), self.at(5, 2), self.at(5, 3), user=YOU) for i in range(9)]
        runs += [run("l%d" % i, self.at(2, 1), self.at(2, 2), self.at(2, 3), user=YOU) for i in range(9)]  # later
        lines = self.lines(runs, first="2026-12-01", last="2026-12-03")
        self.assertIn("- 1 次，收回 9 张，没有我的。", lines)
        self.assertIn("所有人的闲时卡。%s" % self.KEPT, lines)
        self.assertIn("| 集群 | 开跑张数 | 被收回张数 | 要 1 张的请求一般等 | 1 小时后没被收回 |", lines)
        self.assertIn("| gpu_cluster_a | 9 | 9 | 1 小时 | 0% |", lines)
        # The records begin within these days, or the runs from before have been deleted.
        lines = self.lines(runs, first="2026-12-01", last="2026-12-03", covered=local(2026, 12, 1, 14, 25))
        self.assertIn("- 12-01 14:25 以后有 1 次，收回 9 张，没有我的。", lines)
        self.assertIn("所有人的闲时卡，12-01 14:25 以后。%s" % self.KEPT, lines)
        lines = self.lines([], now=self.noon + 20 * MIN, first="2026-11-18", last="2026-11-25")
        self.assertIn("11-23 13:00 以后没有。", lines)
        # Nothing is known of them: nothing is said.
        for kw in ({"covered": local(2026, 12, 4)}, {"covered": None}):
            self.assertNotIn("## 回收潮", self.lines(runs, first="2026-12-01", last="2026-12-03", **kw), kw)
        for kw in ({"first": "2026-11-16", "last": "2026-11-22"}, {"month": "2026-10"}):
            text = self.report(runs, UsageTests.stored(self, "2026-11-20", 5.0), **kw)["markdown"]
            self.assertNotIn("集群", text)

    def test_the_best_and_the_worst_day_are_over(self):
        runs = [run("x", self.at(2, 0), self.at(2, 0), self.at(2, 5)),
                run("y", self.at(1, 0), self.at(1, 0), self.at(1, 9))]
        text = self.report(runs, days=3)["markdown"]
        self.assertIn("- 最多：12-06 周日，9 卡时。\n- 最少：12-05 周六，5 卡时。", text)
        self.assertNotIn("## 每天", self.report(runs, days=2)["markdown"])
        self.assertIn("- 每天都是 24 卡时。", self.report([run("x", self.at(30), self.at(30))], days=3)["markdown"])

    def test_measured(self):
        stored = UsageTests.stored(self, "2026-12-06", 24.0, util=12.0)
        r = run("x", self.at(30), self.at(30))
        lines = self.lines([r], stored)
        # 36 h in the 36 h until noon are one card, of which half of the day that was measured was not used.
        self.assertIn("- 平均利用率 50%，只有 1 天有采样。用上 12 卡时，没用上 12 卡时，合 0.5 张卡。", lines)
        self.assertIn("| Agent RL | 36 | 50% | 0.5 张 | 0 | 0 | 0 | 0 |", lines)
        stored += UsageTests.stored(self, "2026-12-07", 12.0, util=9.0)
        self.assertIn("- 平均利用率 58%，用上 21 卡时，没用上 15 卡时，合 0.4 张卡。", self.lines([r], stored))

    def test_what_was_not_used(self):
        """The same figures as on the page about the usage, by the same rules."""
        def usage(*days, **kw):
            names = [a.day_name(self.noon - n * DAY) for n in range(len(days) - 1, -1, -1)]
            daily = [{"day": name, "gpu_hours": held, "util_hours": used, "by_project": {"p": held or 0},
                      "util_by_project": {} if used is None else {"p": used}} for name, (held, used) in zip(names, days)]
            return dict({"daily": daily, "today": names[-1], "coverage_from": None, "now": self.noon}, **kw)

        def worked(*days, **kw):
            of, own = (a._worked(usage(*days, **kw), pid) for pid in (None, "p"))
            self.assertEqual(of, own)
            return of and (round(of.share, 3), of.used, of.unused, of.cards and round(of.cards, 3))
        self.assertEqual(worked((48, 36), (24, 18)), (.75, 54, 18, .5))
        # Printed, they add up: 100 are 71 and 29, and not 71 and 30.
        self.assertEqual(worked((60, 40.6), (39.9, 29.9)), (.706, 70.5, 29, .817))
        # Of a small part of the hours it is not told what all of the cards did.
        self.assertEqual(worked((48, None), (24, 18)), (.75, 18, 6, None))
        self.assertEqual(worked((48, 24), (24, None)), (.5, 24, 24, 1))
        self.assertIsNone(worked((48, None), (24, None)))
        self.assertEqual(worked((48, 0), (0, None)), (0, 0, 48, 1.333))
        # A day that is not on record is no day without cards, and today begins with the records.
        self.assertEqual(worked((None, None), (24, 12)), (.5, 12, 12, 1))
        self.assertEqual(worked((24, 12), coverage_from=self.noon - 6 * HOUR), (.5, 12, 12, 2))
        self.assertEqual([a._cards_text(x) for x in (0, .04, .05, 3, 9.94, 9.96, 23.5)], ["0.0", "<0.1", "0.1", "3.0", "9.9", "10", "24"])

    def test_the_largest_wave(self):
        # Nine runs with a GPU each, and two hours later two runs with eight.
        runs = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3)) for i in range(9)]
        runs += [run("b%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 5), gpus=8, cluster=B) for i in range(2)]
        text = self.report(runs)["markdown"]
        self.assertIn("- 2 次，收回 25 张，全是我的。\n- 最大的一次：12-07 05:00，gpu_cluster_b，16 张。", text)

    def test_the_runs_do_not_go_back_as_far(self):
        r = run("x", self.at(30), self.at(30))

        def waves(runs):
            return self.report(runs, days=30)["markdown"].split("## 回收潮")[1].split("\n\n")[1].split("\n")[0]
        self.assertEqual(waves([r]), "近 14 天没有。")
        taken = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3)) for i in range(9)]
        self.assertEqual(waves([r] + taken), "- 近 14 天有 1 次，收回 9 张，全是我的。")
        self.assertIn("所有人的闲时卡，近 14 天。%s" % self.KEPT, self.lines([r] + taken, days=30))

    def test_a_panel_that_has_just_been_started(self):
        """It knows two days of the seven, and says so wherever it counts what others did."""
        taken = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3), user=YOU) for i in range(9)]
        for hours, said in ((48, "近 2 天"), (30, "近 30 小时"), (7 * 24, "")):
            text = self.report(taken, days=7, covered=self.noon - hours * HOUR)["markdown"]
            self.assertIn("\n- %s1 次，收回 9 张，" % (said and said + "有 "), text)
            self.assertIn("\n所有人的闲时卡%s。%s\n" % (said and "，" + said, self.KEPT), text)
            text = self.report([run("x", self.at(0, 1), self.at(0, 2))], days=7, covered=self.noon - hours * HOUR)["markdown"]
            self.assertIn("\n## 回收潮\n\n%s没有。\n" % said, text)
        # As long as nothing is known nothing is said about them.
        text = self.report(taken, days=7, covered=None)["markdown"]
        self.assertNotIn("回收潮", text)
        self.assertNotIn("集群", text)

    def test_without_an_account(self):
        runs = [run("w%d" % i, self.at(0, 1), self.at(0, 2), self.at(0, 3), user=YOU) for i in range(9)]
        span = a.span_of(self.noon, 2)
        usage = a.usage_answer([], [], grouper(), self.noon, span, a.usage_since(self.noon, span, 14), None)
        spot = a.spot_answer(runs, grouper(), self.noon, a.report_hours(self.noon, span, 14), "")
        text = a.report_answer(usage, spot, span, 0, account=False)["markdown"]
        self.assertIn("- 1 次，收回 9 张。\n", text)
        self.assertNotIn("我的", text)

    def test_one_run_is_no_rule(self):
        for n, said in ((2, "| — | — | 说不准 |"), (3, "| 1 小时 | 100% | 说不准 |")):
            runs = [run("x%d" % i, self.at(0, 1), self.at(0, 2), user=YOU) for i in range(n)]
            self.assertIn("| gpu_cluster_a | %d | 0 %s\n" % (n, said), self.report(runs)["markdown"])

    def test_a_single_day(self):
        r = run("x", self.at(30), self.at(30))
        text = self.report([r], UsageTests.stored(self, "2026-12-06", 24.0), days=1)["markdown"]
        self.assertTrue(text.startswith("# 算力小结：12-07\n"), text)
        self.assertIn("- 用了 12 卡时，和昨天同一时刻的 12 持平，昨天总共 24。", text)
        more = [r, run("y", self.at(0, 0), self.at(0, 0))]
        text = self.report(more, UsageTests.stored(self, "2026-12-06", 24.0), days=1)["markdown"]
        self.assertIn("- 用了 24 卡时，比昨天同一时刻的 12 多 100%，昨天总共 24。", text)
        # What it had by this time was all that it had.
        early = run("x", self.at(1, 0), self.at(1, 0), self.at(1, 5))
        self.assertIn("- 用了 24 卡时，比昨天的 5 多 380%。", self.report([early] + [
            run("z%d" % i, self.at(0, 0), self.at(0, 0)) for i in range(2)], days=1)["markdown"])

    def test_days_that_are_missing(self):
        r = run("x", self.at(30), self.at(30))
        self.assertIn("- 有 3 天没有记录，没算在内。", self.report([r], days=5, covered=local(2026, 12, 6))["markdown"])
        self.assertNotIn("没有记录", self.report([r], days=5)["markdown"])
        # A day with nothing on it is known.
        self.assertNotIn("没有记录", self.report([run("x", self.at(0, 1), self.at(0, 2))], days=5)["markdown"])

    def test_nothing_at_all(self):
        self.assertIn("\n这段时间没有记录。\n", self.report([], covered=None)["markdown"])
        self.assertNotIn("收回", self.report([], covered=None)["markdown"])
        self.assertIn("- 用了 0 卡时。闲时 0，标准 0。", self.report([])["markdown"])


class EveryAnswerTests(unittest.TestCase):
    def answers(self, runs, samples=(), now=NOW, hours=72):
        """Every answer at once, by the name of its address."""
        g, mine = grouper(runs), [r for r in runs if r.user == ME]
        rows, span = a.usage_days(mine, samples, now, 14, g), a.span_of(now, 14)
        usage = a.usage_answer(mine, rows, g, now, span, a.usage_since(now, span, 14), 0)
        job = mine[0]._asdict() if mine else {"name": "pt-none", "user": ME, "display_name": "", "created": None}
        return {"runs": lambda: a.runs_answer(runs, g, now, hours, "all", ME, True, now - 30 * DAY, lambda since: {}),
                "usage": lambda: usage,
                "project": lambda: a.series_answer(runs, g, now, hours, "project", "mine", ME),
                "cluster": lambda: a.series_answer(runs, g, now, hours, "cluster", "all", ME),
                "quota": lambda: a.series_answer(runs, g, now, hours, "quota", "all", ME),
                "spot": lambda: a.spot_answer(runs, g, now, hours, ME, now - 30 * DAY),
                "forecast": lambda: a.forecast_answer(runs, g, now, ME),
                "matrix": lambda: a.matrix_answer(mine, samples, g, now, hours, ME, ended=True, more=True),
                "history": lambda: a.history_answer(dict(job), samples, [], runs, g, ME, now, runs, now - 30 * DAY),
                "report": lambda: a.report_answer(usage, a.spot_answer(runs, g, now, 336, ME, now - 30 * DAY), span, 0)}

    def test_empty(self):
        for now in (NOW, NOW + .5):
            for name, answer in self.answers([], now=now).items():
                text = json.dumps(answer(), allow_nan=False)
                self.assertNotIn("Infinity", text, name)
        self.assertEqual(self.answers([])["spot"](),
                         {"hours": 72, "now": NOW, "clusters": [], "waves": [], "submit": None})
        self.assertEqual(self.answers([])["forecast"](), {"now": NOW, "jobs": [], "whatif": [], "supply": []})

    def test_without_an_account(self):
        # Nothing is mine then, not even the runs of nobody.
        runs = [run("a", -90, -80, user=""), run("q", -9, user="")]
        runs += [run("w%d" % i, -90, -80, -5, user="") for i in range(5)]
        g, spot = grouper(), a.spot_answer(runs, grouper(), NOW, 24, "")
        self.assertEqual((spot["waves"][0]["gpus"], spot["waves"][0]["mine_gpus"]), (5, 0))
        self.assertEqual(pick(spot["clusters"], "mine_gpus", "mine_queued_gpus"), [(0, 0)])
        self.assertEqual({(h[4], h[5]) for h in spot["clusters"][0]["hourly"]}, {(0, 0)})
        self.assertEqual(a.runs_answer(runs, g, NOW, 24, "mine", "")["rows"], [])
        self.assertEqual(a.series_answer(runs, g, NOW, 24, "cluster", "mine", "")["groups"], [])
        self.assertEqual(a.forecast_answer(runs, g, NOW, "")["jobs"], [])
        self.assertEqual(a.matrix_answer(runs, [], g, NOW, 24, "")["cards"], [])
        self.assertFalse(a.history_answer(dict(runs[0]._asdict()), [], [], runs, g, "")["job"]["mine"])

    def test_odd_records(self):
        for seed in range(10):
            runs = random_runs(seed, n=60)
            runs.append(Run("z:0", "z", "", "", ME, None, None, "UNKNOWN", 1, 0, 0, None, None, None, "unknown"))
            for name, answer in self.answers(runs).items():
                json.dumps(answer(), allow_nan=False)

    def test_nothing_is_changed(self):
        runs = random_runs(3)
        before, g = list(runs), grouper(runs)
        for answer in self.answers(runs).values():
            answer()
        rows = a.usage_days([r for r in runs if r.user == ME], (), NOW, 3, g)
        copy = json.loads(json.dumps(rows))
        a.usage_answer([], rows, g, NOW, a.span_of(NOW, 3), NOW - 3 * DAY, 0)
        self.assertEqual((runs, rows), (before, copy))

    def test_ten_thousand_runs(self):
        """Each takes about a tenth of a second. The limit is far above that, for busy computers: it only
        tells a loop over all pairs of runs."""
        rnd, runs = random.Random(1), []
        for i in range(10000):
            created = -rnd.uniform(0, 14 * 1440)
            started = created + rnd.expovariate(1 / 60.0)
            ended = started + rnd.expovariate(1 / 200.0)
            started, ended = started if started <= 0 else None, ended if ended <= 0 else None
            runs.append(run("r%d" % i, created, started, ended, cluster=rnd.choice((A, B)), user=rnd.choice((ME, YOU)),
                            label=rnd.choice(("agent-1", "rm-2", "eval-3", "x-4"))))
        for name, answer in self.answers(runs, hours=336).items():
            t = time.process_time()
            answer()
            self.assertLess(time.process_time() - t, 3, name)


if __name__ == "__main__":
    unittest.main()
