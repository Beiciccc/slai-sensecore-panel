import bisect
import collections
import json
import math
import os
import random
import re
import tempfile
import time
import types
import unittest
from unittest import mock

from _util import NOW

from scpanel import analytics, demo, gpu, logs, metrics, model
from scpanel import sco as sco_mod
from scpanel.answers import Answers
from scpanel.collector import Collector, doctor_checks
from scpanel.config import DEMO_PROJECTS, ConfigStore
from scpanel.demo import FakeSco
from scpanel.gpu import parse_smi
from scpanel.model import job_key, normalize_job
from scpanel.pool import history_answer, read_pool
from scpanel.projects import Grouper
from scpanel.sco import ACTIVE_STATES, Sco, ScoError, marked_section
from scpanel.store import USAGE_FIELDS, Store

ME = demo.DEMO_ME
HOUR, DAY = 3600.0, 86400.0
FORTNIGHT = 14 * DAY
WORLD = demo.DemoWorld()  # shared: it only remembers what it has worked out


def fake(clock=lambda: NOW, **kw):
    """A FakeSco that does not have to work the world out again."""
    sco = FakeSco(clock=clock, **kw)
    sco.world = WORLD
    return sco


def median(values):
    return sorted(values)[len(values) // 2]


def running(now=NOW, user=ME):
    return [j for j in WORLD.jobs(now, now) if j.user == user and j.running_at(now)]


def hours(days=14, step=HOUR):
    return [NOW - days * DAY + i * step for i in range(1, int(days * DAY / step) + 1)]


class FakeScoTests(unittest.TestCase):
    def setUp(self):
        self.sco = fake()

    def test_only_the_low_level_methods_are_replaced(self):
        self.assertTrue(issubclass(FakeSco, Sco))
        overridden = {k for k, v in vars(FakeSco).items() if callable(v) and k in vars(Sco)}
        self.assertEqual(overridden, {"__init__", "_exec", "_exec_tty", "_stream"})
        for name in ("run", "list_jobs", "describe_job", "get_workers", "list_cci_apps", "afs_dir_quota",
                     "gpu_query", "stream_logs"):
            self.assertIs(getattr(FakeSco, name), getattr(Sco, name))

    def test_allowlist_still_applies(self):
        with self.assertRaises(ScoError) as ctx:
            self.sco.run(["acp", "jobs", "delete", "pt-x"])
        self.assertEqual(ctx.exception.kind, "forbidden_command")
        self.assertEqual(self.sco.calls, [])

    def test_active_list(self):
        raw = self.sco.list_active_jobs("demo-ws")
        self.assertGreater(len(raw), 60)
        self.assertTrue(all(r["state"] in ACTIVE_STATES for r in raw))
        self.assertTrue(all("startup_script" in r["roles"][0] for r in raw))  # same shape as the real thing
        jobs = [normalize_job(r, ME, NOW) for r in raw]
        self.assertLessEqual({j["cluster"] for j in jobs}, {c.name for c in demo.CLUSTERS})
        self.assertTrue(any(j["phase"] == "queued" for j in jobs))
        self.assertTrue(any(j["phase"] == "running" for j in jobs))
        self.assertGreater(len({j["user"] for j in jobs}), 6)

    def test_too_large_pages_are_halved(self):
        raw = self.sco.list_jobs("demo-ws", page_size=500, created_after=NOW - 72 * HOUR, max_pages=2)
        sizes = [a for c in self.sco.calls for a in c if a.startswith("--page-size=")]
        self.assertEqual(sizes[:2], ["--page-size=500", "--page-size=250"])
        self.assertEqual(len(raw), len({r["name"] for r in raw}))

    def test_created_after_and_empty(self):
        self.assertEqual(self.sco.list_jobs("demo-ws", created_after=NOW + 3600), [])
        recent = self.sco.list_jobs("demo-ws", created_after=NOW - 3600)
        self.assertEqual({r["name"] for r in recent},
                         {j.name for j in WORLD.jobs(NOW) if j.created >= NOW - 3600 and j.state_at(NOW)})
        self.assertGreater(len(recent), 10)

    def test_describe_workers_cci_afs(self):
        raw = self.sco.list_active_jobs("demo-ws")
        running_one = next(r for r in raw if r["state"] == "RUNNING")
        desc = self.sco.describe_job("demo-ws", running_one["name"])
        self.assertEqual(desc["name"], running_one["name"])
        self.assertIn("AdditionalProperties", desc)
        workers = self.sco.get_workers("demo-ws", running_one["name"])
        self.assertGreaterEqual(len(workers), 1)
        self.assertEqual(workers[0]["phase"], "Running")
        self.assertIn("vCPU", workers[0]["resource"])
        with self.assertRaises(ScoError) as ctx:
            self.sco.describe_job("demo-ws", "pt-doesnotexist")
        self.assertEqual(ctx.exception.kind, "not_found")
        apps = self.sco.list_cci_apps("demo-ws", ME)
        self.assertGreater(len(apps), 5)
        self.assertTrue(all(a["name"].startswith("app-") and a["cluster"] for a in apps))
        self.assertTrue(all(a["created"] for a in apps))
        # Printed in local time with an offset, read back as UTC.
        self.assertIn("+0800CST", "".join(self.sco.run(["cci", "apps", "list", "-w", "demo-ws"]).split()))
        self.assertTrue(all(NOW - 5 * DAY < a["created"] <= NOW for a in apps))
        for a in apps:
            if len(a["display_name"]) > 28:  # wrapped over two lines of the table
                self.assertTrue(a["display_name"].startswith("notebook-"))
        rows = self.sco.afs_dir_quota(demo.DEMO_VOLUME, "/" + ME)
        self.assertEqual(rows[0]["dir"], "/" + ME)
        self.assertTrue(rows[0]["used_text"].endswith("TB"))
        with self.assertRaises(ScoError):
            self.sco.afs_dir_quota("22222222-2222-4222-8222-222222222222", "/x")
        self.assertEqual(self.sco.version(), "2.0.5-demo")

    def test_the_world_goes_on_after_a_restart(self):
        a = self.sco.list_active_jobs("demo-ws")  # its world has seen other times before
        b = FakeSco(clock=lambda: NOW).list_active_jobs("demo-ws")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        later = fake(lambda: NOW + 60).list_active_jobs("demo-ws")
        common = {r["name"] for r in a} & {r["name"] for r in later}
        self.assertGreater(len(common), 0.8 * len(a))

    def test_nothing_real_in_it(self):
        text = json.dumps(self.sco.list_jobs("demo-ws", created_after=NOW - 6 * HOUR))
        self.assertLessEqual(set(re.findall(r"L\d{9}", text)), {demo.member(n) for n in range(1, 13)})
        self.assertEqual(set(re.findall(r"workspaces/([\w-]+)", text)), {"demo-ws"})
        self.assertEqual(set(re.findall(r'"image_path": "([^/"]+)', text)), {"registry.example.com"})

    def test_render_box_roundtrip(self):
        text = demo.render_box(["A\n(B)", "C"], [["x" * 25 + "\n(name)", "v"]], [10, 4])
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("+") and lines[-1].startswith("+"))
        self.assertEqual(len(lines), 2 + 2 + 4 + 1)


class WorldTests(unittest.TestCase):
    """The fortnight before NOW, the way the pictures in the README show it."""

    @classmethod
    def setUpClass(cls):
        cls.jobs = [j for j in WORLD.jobs(NOW) if j.created >= NOW - FORTNIGHT]
        cls.mine = [j for j in cls.jobs if j.user == ME]
        cls.spot = {c.name: [j for j in cls.jobs if j.cluster is c and j.quota == "SPOT"]
                    for c in (demo.SLOW, demo.FAST)}
        everybody = Store(":memory:")
        try:
            everybody.upsert_jobs([j for _, j in demo._known_runs(WORLD, ME, NOW, NOW - FORTNIGHT)], NOW)
            cls.waves = analytics.waves(everybody.runs_since(NOW - FORTNIGHT), NOW, NOW - FORTNIGHT)
        finally:
            everybody.close()

    def test_my_one_card_jobs(self):
        counts = [sum(j.gpus == 1 and j.quota == "SPOT" for j in running(t)) for t in hours()]
        self.assertTrue(all(20 <= n <= 120 for n in counts), counts)
        self.assertGreater(sum(60 <= n <= 90 for n in counts), 0.7 * len(counts))
        self.assertGreater(len(set(counts)), 20)

    def test_a_lane_asks_again(self):
        lane = sorted((j for j in self.mine if j.display == "agent-node-s05"), key=lambda j: j.created)
        self.assertGreater(len(lane), 8)
        gaps = [b.created - a.end for a, b in zip(lane, lane[1:])]
        self.assertGreaterEqual(min(gaps), 0)
        self.assertLess(median(gaps), 600)

    def test_all_kinds_of_jobs_of_mine(self):
        sizes = collections.Counter(j.spec[2] for j in self.mine)
        self.assertTrue({0, 1, 2, 4, 8} <= set(sizes))  # 0: CPU only, or a slice of a card
        self.assertGreater(sizes[1], 0.9 * len(self.mine))
        self.assertTrue(any(not j.cards for j in self.mine))
        self.assertTrue(any(j.spec[5] for j in self.mine))
        self.assertTrue(any(j.replicas == 2 for j in self.mine))
        for t in hours(step=3 * HOUR):
            now = running(t)
            self.assertLessEqual(sum(j.cluster.debug for j in now), 2)
            self.assertLessEqual(sum(j.gpus for j in now if j.quota == "RESERVED" and not j.cluster.debug), 1)
        busy = [any(j.quota == "RESERVED" and not j.cluster.debug for j in running(t)) for t in hours()]
        self.assertGreater(sum(busy), 0.9 * len(busy))

    def test_four_projects(self):
        group = Grouper(DEMO_PROJECTS)
        self.assertEqual({group.of(j.display, j.name) for j in self.mine}, {"agent", "rm", "longctx", "eval"})
        for t in hours(step=12 * HOUR):
            now = collections.Counter(group.of(j.display) for j in running(t))
            self.assertGreater(now["agent"], max(now["longctx"], now["eval"]))
            self.assertTrue(all(now[p] for p in ("agent", "rm", "longctx")), now)

    def test_two_clusters_with_a_character(self):
        def waits(c):
            return [j.start - j.created for j in self.spot[c.name] if j.gpus == 1 and j.cancel_at is None]

        def last(c, seconds):  # of the runs that had the time
            begun = [j for j in self.spot[c.name] if j.cancel_at is None and j.start < NOW - seconds
                     and (j.end - j.start >= seconds or j.end_state == "FAILED")]
            return sum(j.end - j.start >= seconds for j in begun) / len(begun)

        self.assertGreater(median(waits(demo.SLOW)), 3 * median(waits(demo.FAST)))
        self.assertGreater(last(demo.SLOW, 6 * HOUR), 0.8)
        self.assertLess(last(demo.FAST, 6 * HOUR), 0.6)
        waves = collections.Counter(w["cluster"] for w in self.waves)
        self.assertGreater(waves[demo.FAST.name], 3 * waves[demo.SLOW.name])
        self.assertGreater(waves[demo.SLOW.name], 0)
        self.assertLessEqual(set(waves), {demo.FAST.name, demo.SLOW.name})  # nothing is taken back in the others

    def test_waves_hit_several_people(self):
        shared = 0
        for w in self.waves:
            hit = {j.user for j in self.spot[w["cluster"]]
                   if j.end_state == "FAILED" and j.start and w["t"] <= j.end <= w["t_end"]}
            shared += ME in hit and len(hit) >= 3
        self.assertGreater(shared, 15)

    def test_waits_follow_the_day(self):
        for name, jobs in self.spot.items():
            day, night = [], []
            for j in jobs:
                h = (j.created + 8 * HOUR) % DAY / HOUR
                if j.gpus == 1 and j.cancel_at is None and (10 <= h < 18 or h < 8):
                    (day if h >= 10 else night).append(j.start - j.created)
            self.assertGreater(median(day), 1.5 * median(night), name)

    def test_eleven_other_people(self):
        self.assertEqual({j.user for j in self.jobs}, {demo.member(n) for n in range(1, 13)})
        self.assertGreater(sum(j.user != ME for j in self.jobs), 2000)

    def test_every_state_happens(self):
        seen = collections.Counter()
        for t in hours(step=2 * HOUR):
            for j in WORLD.jobs(t, t):
                seen[j.state_at(t)[0] if j.state_at(t) else None] += 1
        for job in [j for j in self.jobs if j.end_state == "SUSPENDED" and j.start and j.cancel_at is None][:3]:
            seen[job.state_at(job.end - 5)[0]] += 1
        seen.update(j.end_state for j in self.jobs)
        for state in ("STARTING", "RUNNING", "RECOVERING", "RESTARTING", "SUSPENDING", "SUSPENDED", "SUCCEEDED",
                      "FAILED"):
            self.assertGreater(seen[state], 0, state)
        self.assertTrue(any(j.deleted_at and j.deleted_at > j.end for j in self.jobs))  # when it was over
        self.assertTrue(any(j.cancel_at for j in self.jobs))

    def test_spans_agree_with_the_states(self):
        rng = random.Random(1)
        for j in rng.sample(self.jobs, 400):
            for t in [j.created + rng.random() * (j.end - j.created) for _ in range(4)] + [j.end, j.end + 60]:
                st = j.state_at(t)
                self.assertEqual(j.running_at(t), st is not None and st[0] == "RUNNING")
                a, b = j.queued_span()
                self.assertEqual(a <= t < b, st is not None and st[0] == "STARTING")
                a, b = j.held_span() or (0, 0)
                self.assertEqual(a <= t < b, st is not None and st[0] in ("RUNNING", "RECOVERING", "RESTARTING", "SUSPENDING"))

    def test_every_change_is_an_update(self):
        """The store keeps the row with the later update: a job must not seem older than it was."""
        broke = [j for j in WORLD.jobs(NOW, NOW - 3 * DAY) if j.recover]
        self.assertGreater(len(broke), 5)
        for j in broke:
            marks = sorted([j.created, j.start - demo.PULLING, j.start, j.end - demo.STOPPING, j.end] + list(j.recover[:2]))
            states = [j.state_at(t) for t in marks if j.state_at(t)]
            for a, b in zip(states, states[1:]):
                self.assertTrue(b[4] > a[4] if a[0] != b[0] else b[4] >= a[4], (j.name, a, b))

    def test_broken_code_ends_runs_at_once(self):
        t = next(t for t in hours(200, 0.25 * HOUR) if demo._broken(t))
        jobs = [j for j in WORLD.jobs(t + HOUR, t - HOUR) if j.habit == "agent" and demo._broken(j.start or 0)]
        self.assertTrue(any(j.end - j.start < 300 and j.end_state == "FAILED" for j in jobs))


class StoryTests(unittest.TestCase):
    """What must be there whenever somebody looks: checked at every minute of three weeks."""
    MINUTES = [NOW - 14 * DAY + 60 * i for i in range(21 * 1440)]

    @classmethod
    def setUpClass(cls):
        cls.jobs = [j for j in WORLD.jobs(cls.MINUTES[-1] + DAY, cls.MINUTES[0] - 3 * DAY) if j.user == ME]
        cls.told = {name: sorted((j for j in cls.jobs if j.habit == name), key=lambda j: j.created)
                    for name in ("forgotten", "stuck", "passed-over", "refused", "deleted")}

    def always(self, spans):
        """``spans``: [(from, to)]. Whether one of them is there at every minute, and the most at a time."""
        there = [sum(a <= t < b for a, b in spans) for t in self.MINUTES[::7]]
        self.assertGreaterEqual(min(there), 1)
        return max(there)

    def test_the_jobs_are_like_the_others(self):
        for name, jobs in self.told.items():
            self.assertGreater(len(jobs), 20 if name in ("refused", "deleted") else 40, name)
            for j in jobs:
                self.assertTrue(j.created < j.start < j.end if name != "refused" else j.created < j.start == j.end)
                self.assertEqual((j.quota, j.cancel_at, j.deleted_at, j.recover),
                                 ("SPOT", j.end if name == "refused" else None, j.end if name == "deleted" else None, None))
                self.assertIn(Grouper(DEMO_PROJECTS).of(j.display), ("agent", "rm", "longctx"))
                self.assertEqual(WORLD.find(j.name, j.start).uid, j.uid)
        self.assertEqual({j.end_state for j in self.told["stuck"]}, {"SUSPENDED"})

    def test_every_day_one_never_starts_and_one_is_deleted(self):
        """On every day of the calendar, here and where the platform is."""
        for name in ("refused", "deleted"):
            ends = [j.end for j in self.told[name]]
            for hours_east in (0, 8):
                days = collections.Counter(int((t + hours_east * HOUR) // DAY) for t in ends)
                whole = range(min(days) + 1, max(days))
                self.assertGreater(len(whole), 20)
                self.assertEqual({days[d] for d in whole}, {1}, name)
        for j in self.told["refused"][:9]:
            run = normalize_job(WORLD.raw_job(j, j.state_at(j.end)), ME, j.end + 1)
            self.assertEqual((run["phase"], run["started"], run["maybe_preempted"]), ("failed", None, False))
        for j in self.told["deleted"][:9]:
            self.assertEqual((j.state_at(j.end - 1)[0], j.state_at(j.end)), ("RUNNING", None))

    def test_the_panel_sees_that_a_run_was_deleted(self):
        """Live as in a database that is filled with the past: it is over since it was seen last."""
        job = next(j for j in self.told["deleted"] if j.end > NOW - 3 * DAY)
        now = [job.end - 90]
        with tempfile.TemporaryDirectory() as d:
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
            store = Store(os.path.join(d, "panel.db"))
            col = Collector(cfg, store, fake(lambda: now[0]), demo=True, clock=lambda: now[0])
            try:
                for _ in range(3):
                    col.run_cycle(backfill="skip")
                    now[0] += 60
                live, events = store.get_job(job.name), store.job_events(job.name)
            finally:
                col.stop()
                store.close()
        self.assertEqual((live["phase"], live["completed"]), ("deleted", job.end - 30))
        self.assertEqual([e["title"] for e in events][-1], "任务已删除")
        past = next(j for x, j in demo._known_runs(WORLD, ME, now[0], job.end - HOUR) if x is job)
        self.assertEqual([past[k] for k in ("phase", "state", "completed", "run_s")],
                         ["deleted", "DELETED", int(job.end), int(job.end) - int(job.start)])

    def test_a_name_that_nobody_put_back(self):
        """Lost less than six hours ago, after more than one, and neither running nor queued for 15 minutes."""
        jobs = self.told["forgotten"]
        self.assertLessEqual(self.always([(j.end + 900, j.end + 6 * HOUR) for j in jobs]), 2)
        self.assertTrue(all(j.end_state == "FAILED" and j.end - j.start > HOUR for j in jobs))
        names = collections.defaultdict(list)
        for j in self.jobs:
            names[j.display].append(j)
        for j in jobs:
            again = [x for x in names[j.display] if x is not j and x.end > j.end]
            self.assertTrue(all(x.created > j.end + 6 * HOUR for x in again), j.display)

    def test_some_go_with_a_wave_and_some_alone(self):
        everybody = [j for j in WORLD.jobs(self.MINUTES[-1], self.MINUTES[0]) if j.user != ME and j.quota == "SPOT"
                     and j.end_state == "FAILED" and j.cancel_at is None]
        with_others = [any(x.cluster is j.cluster and abs(x.end - j.end) <= 300 for x in everybody)
                       for j in self.told["forgotten"] if j.end < self.MINUTES[-1]]
        self.assertGreater(sum(with_others), 5)
        self.assertGreater(len(with_others) - sum(with_others), 5)

    def test_a_card_that_does_nothing_for_hours(self):
        jobs = self.told["stuck"]
        self.assertLessEqual(self.always([(j.stuck + 6 * HOUR, j.end) for j in jobs]), 2)
        for j in jobs[::7]:
            self.assertEqual(j.rhythm().stops, j.stuck)
            before = [j.rhythm().read(0, 0, j.start + (j.stuck - j.start) * x / 40)[0] for x in range(8, 40)]
            self.assertGreater(median(before), 30)
            for t in (j.stuck, j.stuck + 5 * HOUR, j.end - 1):
                util, mem = j.rhythm().read(0, 0, t)[:2]
                self.assertEqual(util, 0)
                self.assertGreater(mem, 40)  # it holds everything
            self.assertIn("no sign of life", demo.JobLog(j).between(j.stuck - 60, j.end))

    def test_a_request_that_others_overtake(self):
        jobs = self.told["passed-over"]
        self.assertLessEqual(self.always([(j.created + 2.2 * HOUR, j.start) for j in jobs]), 2)
        started = [(x.created, x.start, x.gpus) for x in WORLD.jobs(self.MINUTES[-1], self.MINUTES[0] - DAY)
                   if x.cancel_at is None and x.quota == "SPOT" and x.cluster is demo.FAST]
        for j in jobs:
            t = j.created + 2.2 * HOUR
            if self.MINUTES[0] < t < self.MINUTES[-1] - DAY:
                self.assertIs(j.cluster, demo.FAST)
                self.assertGreater(sum(j.created < created and start <= t for created, start, _ in started), 0)
                self.assertGreater(sum(j.created < created and start < j.start and gpus >= j.gpus
                                       for created, start, gpus in started), 0)

    def test_runs_that_end_alone(self):
        """At any hour the last day has some run of mine that was lost when no card of anybody else was."""
        lost = [j for j in WORLD.jobs(NOW) if j.quota == "SPOT" and j.end_state == "FAILED" and j.cancel_at is None and j.gpus]
        others = {c.name: sorted(j.end for j in lost if j.user != ME and j.cluster is c) for c in demo.CLUSTERS}

        def alone(j):
            some = others[j.cluster.name]
            i = bisect.bisect_left(some, j.end - 300)
            return i == len(some) or some[i] > j.end + 300
        ends = sorted(j.end for j in lost if j.user == ME and alone(j))
        for t in hours(13):
            self.assertGreater(bisect.bisect(ends, t) - bisect.bisect(ends, t - DAY), 5)

    def test_requests_that_fail_before_they_run(self):
        refused = [j for j in self.jobs if j.cancel_at is not None and j.end_state == "FAILED"]
        self.assertGreater(len(refused), 20)
        for j in refused:
            self.assertEqual(j.state_at(j.end)[:4], ("FAILED", None, j.end, None))
            run = normalize_job(WORLD.raw_job(j, j.state_at(j.end)), ME, j.end + 1)
            self.assertEqual((run["phase"], run["started"], run["completed"]), ("failed", None, float(int(j.end))))
            self.assertLess(j.end - j.created, 100)
            self.assertEqual([e[:4] for e in demo._job_events(j, run)], [(j.end, "error", "job_failed", "任务失败")])
        self.assertLess(len(refused), 0.05 * len(self.jobs))


class ChanceTests(unittest.TestCase):
    def test_hash_has_no_pattern(self):
        values = [demo._hash(7, i) for i in range(4000)]
        self.assertTrue(all(0 <= v < 1 for v in values))
        mean = sum(values) / len(values)
        self.assertAlmostEqual(mean, 0.5, delta=0.02)
        spread = sum((v - mean) ** 2 for v in values)
        for lag in range(1, 9):
            both = sum((a - mean) * (b - mean) for a, b in zip(values, values[lag:]))
            self.assertLess(abs(both / spread), 0.06, lag)

    def test_noise_is_smooth(self):
        values = [demo._noise(3, i / 50.0) for i in range(2000)]
        self.assertTrue(all(-1 <= v <= 1 for v in values))
        self.assertGreater(max(values) - min(values), 1.5)
        self.assertLess(max(abs(a - b) for a, b in zip(values, values[1:])), 0.07)

    def test_readings_average_to_the_value(self):
        rng = random.Random(4)
        for value in (0, 0.4, 3, 47.3, 99.6, 100):
            got = demo._around(rng, value, 12, 6, 100)
            self.assertTrue(all(0 <= g <= 100 and isinstance(g, int) for g in got))
            self.assertAlmostEqual(sum(got) / 6.0, value, delta=0.6)

    def test_busy_follows_the_campus(self):
        noon, night = demo.day_start(20000) + 11 * HOUR, demo.day_start(20000) + 4.5 * HOUR
        self.assertEqual(demo.campus_day(noon), 20000)
        self.assertGreater(demo.busy(noon), 6 * demo.busy(night))
        weekend = [demo.busy(noon + d * DAY) for d in range(7)]
        self.assertEqual(sum(b < 0.9 * max(weekend) for b in weekend), 2)


class RhythmTests(unittest.TestCase):
    def cards(self, t=NOW):
        return [(j, n, g) for j in running(t) if j.cards for n in range(j.replicas) for g in range(j.cards)]

    def test_smooth(self):
        for kind in ("agent", "rm", "longctx", "eval"):
            job = next(j for j in running() if j.display.startswith(kind + "-"))
            read, end = job.rhythm().read, min(job.end, job.start + 6 * HOUR)
            last = read(0, 0, job.start)
            for i in range(1, int((end - job.start) / 2)):
                now = read(0, 0, job.start + 2 * i)
                stops = job.rhythm().stops
                if stops is None or not job.start + 2 * i - 2 <= stops <= job.start + 2 * i:
                    self.assertLess(abs(now[0] - last[0]), 12, (kind, i))
                    self.assertLess(abs(now[1] - last[1]), 7, (kind, i))
                last = now

    def test_the_projects_differ(self):
        use = collections.defaultdict(list)
        for t in hours(2, 1.5 * HOUR):
            for j, n, g in self.cards(t):
                if not j.cluster.debug:
                    use[j.kind].append(j.rhythm().read(n, g, t)[0])
        mean = {k: sum(v) / len(v) for k, v in use.items()}
        self.assertTrue(45 < mean["agent"] < 70, mean)
        self.assertTrue(75 < mean["reward"] < 93, mean)
        self.assertTrue(80 < mean["longctx"] < 99, mean)
        spread = {}
        for k, v in use.items():
            v = [x for x in v if x >= gpu.LOW_UTIL_PCT]  # those that work
            spread[k] = math.sqrt(sum((x - sum(v) / len(v)) ** 2 for x in v) / len(v))
        self.assertGreater(spread["agent"], 1.5 * spread["longctx"])

    def test_pauses(self):
        job = next(j for j in running() if j.kind == "reward" and j.rhythm().stops is None and NOW - j.start > 3 * HOUR)
        values = [job.rhythm().read(0, 0, NOW - 60 * i)[0] for i in range(170)]
        self.assertLess(min(values), 65)
        self.assertGreater(median(values), 85)

    def test_history_agrees_with_nvidia_smi(self):
        checked = 0
        for job in running():
            if not job.cards or job.spec[5] or checked >= 12:
                continue
            out = parse_smi(marked_section(WORLD.smi_output(job, 0, NOW)))
            self.assertEqual(len(out["gpus"]), job.cards)
            for g in out["gpus"]:
                util, mem, temp, power, bandwidth = job.rhythm().read(0, g["index"], NOW)
                self.assertAlmostEqual(g["util"], util, delta=1.0)
                self.assertAlmostEqual(g["mem_pct"], mem, delta=0.2)
                self.assertAlmostEqual(g["temp_c"], temp, delta=1.0)
                self.assertAlmostEqual(g["power_w"], power, delta=2.0)
                self.assertAlmostEqual(g["mem_util"], util * bandwidth, delta=1.5)
            checked += 1
        self.assertEqual(checked, 12)

    def test_cards_that_are_not_used(self):
        holding, empty = [], []
        for t in hours(7, 6 * HOUR):
            cards = [j.rhythm().read(n, g, t) for j, n, g in self.cards(t) if t - j.start > 1800]
            holding.append(sum(c[0] < gpu.LOW_UTIL_PCT and c[1] > 40 for c in cards))
            empty.append(sum(c[0] < gpu.LOW_UTIL_PCT and c[1] < gpu.IDLE_MEM_PCT for c in cards))
        self.assertTrue(1 <= sum(holding) / len(holding) <= 6, holding)
        self.assertTrue(0.3 <= sum(empty) / len(empty) <= 3, empty)

    def test_now_and_then_a_query_fails(self):
        cards = self.cards()
        out = [WORLD.times_out(j, n, NOW + 300 * i) for j, n, _ in cards for i in range(60)]
        self.assertTrue(0.005 < sum(out) / len(out) < 0.05, sum(out) / len(out))


class DemoGpuTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(sco_mod, "tty_supported", lambda: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sco = fake()

    def my_running(self):
        raw = self.sco.list_active_jobs("demo-ws")
        return [j for j in (normalize_job(r, ME, NOW) for r in raw) if j["mine"] and j["phase"] == "running"]

    def test_query_answers_look_like_nvidia_smi(self):
        jobs = [j for j in self.my_running() if j["gpus"]]
        self.assertTrue(jobs)
        seen = 0
        for j in sorted(jobs, key=lambda j: -j["gpus"])[:8]:
            per_node = model.node_gpu_pairs(j)[0][0]
            for w in self.sco.get_workers("demo-ws", j["name"]):
                self.assertRegex(w["name"], r"^pt-[0-9a-f]{32}-worker-\d+$")
                try:
                    out = parse_smi(self.sco.gpu_query("demo-ws", j["name"], w["name"]))
                except ScoError as e:
                    self.assertEqual(e.kind, "timeout")  # the demo times out now and then
                    continue
                seen += 1
                self.assertEqual(len(out["gpus"]), per_node)
                self.assertEqual(out["samples"], 6)
                self.assertEqual(out["gpus"][0]["name"], "H100 80GB HBM3")
        self.assertGreater(seen, 0)
        args = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "exec"]]
        self.assertTrue(args)
        self.assertTrue(all(len(a) == 6 for a in args))

    def job_like(self, wanted):
        return next(j for j in WORLD.jobs(NOW) if j.cancel_at is None and wanted(j))

    def test_cpu_only_and_slices(self):
        job = self.job_like(lambda j: j.spec == demo.DEBUG_CPU)
        with self.assertRaises(ScoError) as ctx:
            parse_smi(marked_section(WORLD.smi_output(job, 0, job.start + 60)))
        self.assertEqual(ctx.exception.kind, "no_nvidia_smi")
        job = self.job_like(lambda j: j.spec == demo.MIG_SPEC and j.end - j.start > 1200)
        out = parse_smi(marked_section(WORLD.smi_output(job, 0, job.start + 900)))
        self.assertEqual(len(out["gpus"]), 1)
        self.assertIsNone(out["gpus"][0]["util"])
        self.assertGreater(out["gpus"][0]["mem_pct"], 1)

    def test_unknown_worker(self):
        with self.assertRaises(ScoError) as ctx:
            self.sco.gpu_query("demo-ws", self.my_running()[0]["name"], "pt-%s-worker-9" % ("f" * 32))
        self.assertEqual(ctx.exception.kind, "not_found")

    def test_node_mix_has_more_than_single_gpu_nodes(self):
        jobs = [normalize_job(r, ME, NOW) for r in self.sco.list_active_jobs("demo-ws")]
        mix = metrics.node_composition(jobs, ME)
        sizes = {r["gpus"] for r in mix["running"]["by_gpus"] if r["nodes"]}
        self.assertTrue(sizes & {2, 4, 8}, sizes)
        self.assertIn(1, sizes)
        self.assertGreater(mix["queued"]["nodes"] + mix["running"]["nodes"], 3)


class SeedTests(unittest.TestCase):
    """What an empty demo database is filled with."""

    @classmethod
    def setUpClass(cls):
        cls.store = Store(":memory:")
        cls.added = demo.seed_history(cls.store, WORLD, ME, NOW, sampled=True)

    @classmethod
    def tearDownClass(cls):
        cls.store.close()

    def test_how_much(self):
        s = self.store
        points = s.history_since(0)
        self.assertEqual(len(points), self.added)
        self.assertTrue(800 < len(points) < 1200, len(points))
        for some, step in ((points, 1800), (s.gpu_history_since(0), HOUR)):
            times = [p["t"] for p in some]
            self.assertLess(times[0], NOW - FORTNIGHT + 2 * HOUR)
            self.assertTrue(NOW - 600 < times[-1] < NOW)
            self.assertLessEqual(max(b - a for a, b in zip(times, times[1:])), step + 1)
        samples = s.gpu_samples_since(0)
        self.assertLess(min(x[0] for x in samples), NOW - 1.95 * DAY)
        self.assertGreater(min(x[0] for x in samples), NOW - 2.05 * DAY)
        self.assertGreater(len({x[0] for x in samples}), 400)
        self.assertEqual(len({r["day"] for r in s.usage_since("2000")}), 120)
        self.assertEqual(s.kv_get("workspace"), "demo-ws")
        self.assertEqual(s.kv_get("ws:synced_at"), NOW)
        self.assertLessEqual(s.kv_get("ws:coverage_from"), NOW - FORTNIGHT)
        self.assertGreater(len(s.afs_samples_since(0)), 100)

    def test_the_second_start_adds_nothing(self):
        before = self.store.last_event_id()
        self.assertEqual(demo.seed_history(self.store, WORLD, ME, NOW + 60, sampled=True), 0)
        self.assertEqual(self.store.last_event_id(), before)

    def test_jobs_are_what_the_parser_makes_of_them(self):
        runs = demo._known_runs(WORLD, ME, NOW, NOW - FORTNIGHT)
        self.assertGreater(len(runs), 8000)
        deleted = [(job, j) for job, j in runs if j["phase"] == "deleted"]
        self.assertIn(len(deleted), (14, 15))
        for job, j in runs[::23]:
            if j["phase"] != "deleted":
                st = job.state_at(NOW) or job.state_at(job.deleted_at - 1)
                self.assertEqual(j, normalize_job(WORLD.raw_job(job, st), ME, NOW))
        for job, j in deleted:
            was = normalize_job(WORLD.raw_job(job, job.state_at(job.deleted_at - 1)), ME, NOW)
            self.assertEqual(j, model.refresh(model.mark_deleted(was, int(job.deleted_at)), NOW))

    def test_trend_is_what_the_collector_counts(self):
        for point in self.store.history_since(0)[::130]:
            jobs = [(j, j.state_at(point["t"])) for j in WORLD.jobs(NOW, point["t"])]
            want = metrics.history_point([normalize_job(WORLD.raw_job(j, st), ME, point["t"]) for j, st in jobs if st],
                                         ME, point["t"], point["afs_used"])
            self.assertEqual({k: v for k, v in point.items() if k != "id"}, want)

    def test_gpu_trend_is_what_the_sampler_counts(self):
        empty, t = {}, self.store.gpu_history_since(0)[-1]["t"]
        some = [(j, "key%d" % i, ["key%d|%d" % (i, n) for n in range(j.replicas)])
                for i, j in enumerate(running(t)) if j.cards]
        for back in (300, 0):
            rows, traffic = demo._round(some, t - back)
            point = demo._gpu_point(t - back, rows, traffic, empty)
        nodes = collections.defaultdict(list)
        for (node, i, _, util, mem, _, _), mem_util in zip(rows, traffic):
            g = {"index": i, "util": util, "mem_pct": mem, "mem_util": mem_util}
            nodes[node].append(dict(g, maybe_idle=empty.get((node, i), 0) >= gpu.IDLE_STREAK))
        want = gpu.trend_point(t, gpu.summarize([{"gpus": g, "sampled_at": t} for g in nodes.values()]))
        self.assertEqual(point, want)
        self.assertEqual(self.store.gpu_history_since(t)[0]["gpus"], want["gpus"])
        self.assertEqual(self.store.gpu_history_since(t)[0]["util"], want["util"])

    def test_samples_agree_with_nvidia_smi(self):
        by_key = {job_key(j): job for job, j in demo._known_runs(WORLD, ME, NOW, NOW - 2 * DAY)}
        samples = [s for s in self.store.gpu_samples_since(NOW - 1.5 * DAY) if s[4] is not None]
        for t, node, i, key, util, mem, temp, power in random.Random(2).sample(samples, 25):
            job, worker = by_key[key], node[len(key) + 1:]
            n = [WORLD.worker_name(job, k) for k in range(job.replicas)].index(worker)
            g = parse_smi(marked_section(WORLD.smi_output(job, n, t)))["gpus"][i]
            self.assertAlmostEqual(util, g["util"], delta=1.0)
            self.assertAlmostEqual(mem, g["mem_pct"], delta=0.2)
            self.assertAlmostEqual(temp, g["temp_c"], delta=1.0)
            self.assertAlmostEqual(power, g["power_w"], delta=2.0)

    def test_last_round(self):
        nodes = self.store.latest_gpu_nodes(NOW - HOUR)
        info = self.store.kv_get("ws:gpu_round")
        self.assertEqual(info["planned"], len(nodes))
        self.assertEqual(info["sampled"] + info["failed"], info["planned"])
        self.assertEqual(sum(not n["ok"] for n in nodes), info["failed"])
        self.assertTrue(all(n["gpus"] for n in nodes))
        self.assertGreater(gpu.summarize(nodes)["avg_util"], 40)

    def test_daily_usage(self):
        days = collections.defaultdict(dict)
        for r in self.store.usage_since("2000"):
            days[r["day"]][r["project"]] = r
        names = sorted(days)
        self.assertEqual(names, [analytics.day_name(analytics.day_start(NOW, n - 119)) for n in range(120)])
        for name in names:
            rows = days[name]
            self.assertIn("", rows)
            for field in set(USAGE_FIELDS) - {"day", "project", "name", "peak_gpus"}:
                self.assertAlmostEqual(rows[""][field], sum(r[field] for p, r in rows.items() if p), delta=0.1, msg=field)
            total = rows[""]
            self.assertAlmostEqual(total["gpu_hours"], total["spot_hours"] + total["reserved_hours"], delta=0.1)
            self.assertLessEqual(total["never_started"], total["failed"])
        for project in ("", "agent", "rm", "longctx", "eval"):
            known = [days[n][project] for n in names[-14:-1]]
            before = [days[n][project] for n in names[:-15]]
            for field, most in (("gpu_hours", 1.6), ("runs", 1.6), ("peak_gpus", 1.6), ("util_hours", 1.7)):
                a, b = [sum(r[field] for r in rows) / len(rows) for rows in (known, before)]
                self.assertTrue(1 / most < a / b < most, (project, field, a, b))
            if not project:  # of the smaller figures only the sums are alike
                for field in ("finished", "failed", "never_started", "reclaimed", "stopped"):
                    a, b = [sum(r[field] for r in rows) / len(rows) for rows in (known, before)]
                    self.assertTrue(.6 < a / b < 1.7, (field, a, b))
        total = [days[n][""]["gpu_hours"] for n in names[:-1]]
        self.assertGreater(len({round(x) for x in total}), 80)  # no two days alike

    def test_what_was_lent(self):
        """The hours against those that one gets by looking at the pool every ten minutes."""
        start, spans = self.store.lending_since(0)
        self.assertLess(start, NOW - FORTNIGHT + 2 * HOUR)
        names = {s.job for s in spans if s.job}
        runs = self.store.runs_named(names, ME)
        self.assertEqual({r.name for r in runs}, names)
        got = history_answer(spans, start, runs, {}, NOW, 24)
        want = collections.Counter()
        for t in hours(1, 600):
            want.update((j["owner"], j["serving"]) for j in demo.demo_pool(WORLD, t - 300)["jobs"].values() if j["serving"])
        self.assertEqual({(p["from"], p["to"]) for p in got["pairs"]}, set(want))
        for p in got["pairs"]:
            self.assertAlmostEqual(p["gpu_hours"], want[p["from"], p["to"]] / 6.0, delta=1.5)
            self.assertNotIn(None, p["course"])
        # The next look of the panel finds everything noted already.
        self.store.note_lending(demo.demo_pool(WORLD, NOW), NOW)
        self.assertEqual(self.store.lending_since(0), (start, spans))

    def test_what_the_pages_make_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            answers = Answers(ConfigStore(os.path.join(d, "config.json"), demo=True), self.store, lambda: NOW)
            answers.renew(Grouper(DEMO_PROJECTS))
            # A card at rest since long before the time that the wall shows.
            cards = [c for c in answers.value("matrix", hours=6)["cards"] if c["low_since"]]
            self.assertLess(min(c["low_since"] for c in cards), NOW - 6 * HOUR)
            self.assertIn("stall", {c["state"] for c in cards})
            self.assertGreater(sum(j["overtaken"]["n"] > 0 for j in answers.value("forecast")["jobs"] if j["overtaken"]), 0)
            runs = answers.value("runs", hours=24, scope="mine")
            lost = [r for r in (dict(zip(runs["fields"], row)) for row in runs["rows"]) if r["reclaimed"]]
            self.assertTrue({r["near"] == 0 for r in lost} == {True, False} and None not in {r["near"] for r in lost})
            self.assertGreater(answers.value("usage", days=7)["totals"]["never_started"], 0)

    def test_events(self):
        events = self.store.recent_events(5000)
        self.assertGreater(len(events), 300)
        self.assertTrue({e["kind"] for e in events} >= {"job_running", "job_finished", "job_failed", "queue_long"})
        self.assertTrue(all(NOW - DAY <= e["t"] <= NOW for e in events))


class SmallSeedTests(unittest.TestCase):
    """The same with three days of history, for what does not need two weeks."""

    def setUp(self):
        patcher = mock.patch.multiple(demo, HISTORY_DAYS=3, USAGE_DAYS=20, TREND_STEPS=((3 * DAY, 1800.0),),
                                      CARD_STEPS=((3 * DAY, 2 * HOUR),))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def seed(self, now=NOW, sampled=True):
        return demo.seed_history(self.store, WORLD, ME, now, sampled)

    def test_what_was_missed_is_made_up_for(self):
        self.seed(NOW - 9 * HOUR)
        for minute in range(3):  # a few rounds, then the panel is closed
            t = NOW - 9 * HOUR + 60 * minute
            self.store.note_lending(demo.demo_pool(WORLD, t), t)
        self.assertLess(max(s.last for s in self.store.lending_since(0)[1]), t)  # written when it changes, not later
        self.store.add_history({"t": t, "ws": {}, "mine": {}, "c": {}, "afs_used": None})
        first = len(self.store.history_since(0))
        day = analytics.day_name(NOW - 9 * HOUR)
        partial = {r["project"]: r["gpu_hours"] for r in self.store.usage_since(day) if r["day"] == day}
        self.assertTrue(10 < self.seed() < 25)
        times = [p["t"] for p in self.store.history_since(0)]
        self.assertEqual(len(times), len(set(times)))
        self.assertGreater(len(times), first)
        self.assertLess(max(b - a for a, b in zip(times, times[1:])), 3700)
        cards = [p["t"] for p in self.store.gpu_history_since(0)]
        self.assertLess(max(b - a for a, b in zip(cards, cards[1:])), 4.1 * HOUR)
        after = {r["project"]: r["gpu_hours"] for r in self.store.usage_since(day) if r["day"] == day}
        self.assertGreater(after[""], partial[""])
        dedupe = [(e["kind"], e["job"], e["t"]) for e in self.store.recent_events(5000)]
        self.assertEqual(len(dedupe), len(set(dedupe)))
        self.assertEqual(self.store.kv_get("ws:synced_at"), NOW)
        # What was lent is there without a gap, and nothing of it twice.
        start, spans = self.store.lending_since(0)
        self.assertEqual([(s.first, s.last) for s in spans if not s.job], [(start, NOW)])
        for name in {s.job for s in spans if s.job}:
            some = sorted((s.first, s.last) for s in spans if s.job == name)
            self.assertTrue(all(a[1] <= b[0] for a, b in zip(some, some[1:])), some)

    def test_another_world_starts_over(self):
        old = normalize_job(fake().list_active_jobs("demo-ws")[0], ME, NOW)
        for marker in (None, demo.WORLD - 1):  # half filled or from 0.4, filled by an earlier world
            self.store.upsert_jobs([dict(old, name="pt-old", uid="0" * 32)], NOW)
            self.store.add_history({"t": NOW - 60, "ws": {}, "mine": {}, "c": {}, "afs_used": None})
            self.store.kv_set("workspace", "demo-ws")
            self.store.kv_set("demo:world", marker)
            self.assertGreater(self.seed(), 100)
            self.assertIsNone(self.store.get_job("pt-old"))
            self.assertTrue(all(p["ws"] for p in self.store.history_since(0)))

    def test_another_workspace_is_left_alone(self):
        self.store.kv_set("workspace", "other-ws")
        self.assertEqual(self.seed(), 0)
        self.assertEqual((self.store.count_jobs(), self.store.history_since(0)), (0, []))

    def test_without_a_terminal_there_are_no_gpu_figures(self):
        with mock.patch.object(sco_mod, "tty_supported", lambda: False):
            self.assertGreater(self.seed(sampled=None), 100)
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertEqual(self.store.gpu_samples_since(0), [])
        rows = self.store.usage_since("2000")
        self.assertEqual(len({r["day"] for r in rows}), 20)
        self.assertEqual({r["util_hours"] for r in rows}, {None})
        self.assertGreater(sum(r["gpu_hours"] for r in rows), 1000)

    def test_somebody_else_gets_no_made_up_days(self):
        demo.seed_history(self.store, WORLD, demo.member(6), NOW, sampled=False)
        rows = self.store.usage_since("2000")
        self.assertLessEqual(len({r["day"] for r in rows}), 5)
        self.assertGreater(sum(r["runs"] for r in rows), 0)


class MomentsTests(unittest.TestCase):
    def test_counted_back_from_the_last(self):
        steps = ((3600, 600), (7200, 1200))
        self.assertEqual(demo._moments(0, 10000, steps), [3400, 4600, 5800, 7000, 7600, 8200, 8800, 9400, 10000])
        self.assertEqual(demo._moments(8800, 10000, steps), [9400, 10000])  # the known one is not repeated
        self.assertEqual(demo._moments(9900, 10000, steps), [10000])
        self.assertEqual(demo._moments(10000, 10000, steps), [])


class DemoCollectorTests(unittest.TestCase):
    def test_full_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
            store = Store(os.path.join(d, "panel.db"))
            col = Collector(cfg, store, fake(), demo=True, clock=lambda: NOW)
            try:
                snap = col.run_cycle(backfill="sync")
                self.assertTrue(snap["demo"])
                self.assertEqual(len(snap["clusters"]), 4)
                self.assertGreater(snap["summary"]["ws"]["running_jobs"], 50)
                self.assertGreater(len(snap["recent"]), 20)
                self.assertGreaterEqual(len(snap["users"]), 6)
                self.assertIsNotNone(snap["afs"])
                self.assertEqual(cfg.get()["afs_volume_id"], demo.DEMO_VOLUME)
                blob = json.dumps(snap)
                self.assertNotIn("startup_script", blob)
                self.assertNotIn("base64", blob)
                checks = doctor_checks(cfg.get(), fake(), d)
                # GPU sampling is the one check that may only warn (no pseudo-terminal on Windows).
                self.assertTrue(all(c["ok"] or (c.get("warn") and c["name"] == "显卡采样") for c in checks), checks)
                self.assertIn("node_mix", snap)
                self.assertIn("gpu", snap)
            finally:
                col.stop()
                store.close()

    def test_seeded_events_are_the_ones_the_collector_notes(self):
        now = [NOW]
        with tempfile.TemporaryDirectory() as d:
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
            store = Store(os.path.join(d, "panel.db"))
            col = Collector(cfg, store, fake(lambda: now[0]), demo=True, clock=lambda: now[0])
            try:
                for i in range(10):
                    now[0] = NOW + 240 * i
                    col.run_cycle(backfill="skip")
                noted = {(e["kind"], e["job"]): e for e in store.recent_events(500) if e["kind"].startswith("job_")}
            finally:
                col.stop()
                store.close()
        self.assertGreater(len(noted), 10)
        words = {}
        for job, j in demo._known_runs(WORLD, ME, now[0], NOW - HOUR):
            if j["mine"]:
                words.update({(kind, j["name"]): (level, title, body)
                              for _, level, kind, title, body in demo._job_events(job, j)})
        for key, e in noted.items():
            self.assertEqual((e["level"], e["title"], e["body"]), words[key])


class LogTests(unittest.TestCase):
    TIME_RE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] ")

    def job(self, kind, least=HOUR):
        return next(j for j in sorted(running(), key=lambda j: j.name)
                    if j.kind == kind and NOW - j.start > least and j.rhythm().stops is None)

    def test_a_followed_log_has_no_seam(self):
        rng = random.Random(6)
        for kind in ("agent", "reward", "longctx", "eval"):
            job = self.job(kind, 0)
            for _ in range(6):
                a, b, c = sorted(rng.uniform(job.start - 60, job.end + 60) for _ in range(3))
                b, c = min(b, a + 4 * HOUR), min(c, a + 5 * HOUR)
                log = demo.JobLog(job)
                self.assertEqual(log.between(a, b) + log.between(b, c), demo.JobLog(job).between(a, c))

    def test_everything_is_printed_in_order(self):
        for kind in ("agent", "reward", "longctx", "eval"):
            log = demo.JobLog(self.job(kind, 0))
            for pieces in [log._head()] + [log._cycle(k) for k in range(9)]:
                times = [t for t, _ in pieces]
                self.assertEqual(times, sorted(times), kind)
            begin, end = log.rhythm.zero + 3 * log.rhythm.period, log.rhythm.zero + 4 * log.rhythm.period
            self.assertTrue(all(begin <= t <= end for t, _ in log._cycle(3)))

    def test_the_last_lines(self):
        for kind in ("agent", "reward", "longctx"):
            job = self.job(kind, 6 * HOUR)
            text = demo.JobLog(job).tail(NOW)
            self.assertEqual(text, demo.JobLog(job).tail(NOW))
            self.assertEqual(text.count("\n"), 1000)
            self.assertIn("\r", text)
            for word in ("lr ", "tok/s", "loss ", "eval at step", "WARN ", "upload: 100%"):
                self.assertIn(word, text, kind)
            self.assertLess(len(demo.JobLog(job).tail(NOW, 40).split("\n")), 42)
        text = demo.JobLog(self.job("eval", 0)).tail(NOW)
        self.assertRegex(text, r"part \d+/\d+: +\d+%")

    def test_the_loss_goes_down(self):
        for kind in ("agent", "reward", "longctx"):
            log = demo.JobLog(self.job(kind))
            first, later = [sum(log.loss(s + i) for i in range(50)) for s in (0, 2000)]
            self.assertLess(later, 0.8 * first)
            self.assertLess(log.lr(0), log.lr(400))
            self.assertLess(log.lr(log.total), 0.2 * log.rate)
            self.assertGreater(len({round(log.loss(s), 4) for s in range(500, 540)}), 15)

    def test_steps_go_on_from_one_cycle_to_the_next(self):
        log = demo.JobLog(self.job("reward", 3 * HOUR))
        r = log.rhythm
        text = log.between(r.zero, r.zero + 3 * r.period)
        steps = [int(s) for s in re.findall(r"step (\d+)/", text)]
        self.assertEqual(steps, list(range(1, len(steps) + 1)))
        self.assertGreater(len(steps), 500)
        self.assertEqual(steps[-1], log._steps_until(r.zero + 3 * r.period - 1))

    def test_the_log_and_the_cards_rest_together(self):
        log = demo.JobLog(self.job("reward", 3 * HOUR))
        r = log.rhythm
        k = r.cycle(NOW)[0] - 1
        use = {"step": [], "saving": []}
        for t, text in log._cycle(k):
            word = text[22:].split(" ")[0]
            if word in use:
                use[word].append(r.read(0, 0, t)[0])
        self.assertGreater(median(use["step"]), 80)
        self.assertLess(max(use["saving"]), 70)

    def test_a_secret_and_its_mask(self):
        for kind in ("agent", "reward", "longctx", "eval"):
            lines = demo.JobLog(self.job(kind, 0)).tail(NOW).split("\n")
            secret = [x for x in lines if demo.AOSS_SECRET in x]
            self.assertTrue(secret, kind)
            for line in secret:
                shown = logs.mask_line(line)
                self.assertNotIn(demo.AOSS_SECRET, shown)
                self.assertIn(logs.MASK, shown)
            plain = [x for x in lines if demo.AOSS_SECRET not in x and "\r" not in x]
            self.assertEqual([logs.mask_line(x) for x in plain], plain)

    def test_a_job_that_hangs_says_nothing_more(self):
        found = {"hangs": 0, "gone": 0}
        for job in WORLD.jobs(NOW):
            r = job.rhythm() if job.user == ME and job.cards and job.cancel_at is None else None
            what = "hangs" if r and r.hangs else "gone" if r and r.gone else None
            if what is None or found[what] >= 3:
                continue
            found[what] += 1
            log = demo.JobLog(job)
            text = log.between(r.stops - 600, job.end)
            self.assertRegex(text.split("\n")[-2], "no sign of life" if r.hangs else "exit code 1")
            self.assertNotIn("\n\n", text)
            self.assertEqual(log.between(r.stops + 1, job.end), "")
        self.assertEqual(found, {"hangs": 3, "gone": 3})

    def stream(self, sco, name, stop_at, clock):
        out = []

        def on_text(data):
            out.append((clock[0], data))

        def sleep(seconds):
            self.assertLessEqual(seconds, 0.25)
            clock[0] += seconds

        own = types.SimpleNamespace(sleep=sleep, time=time.time, gmtime=time.gmtime, strftime=time.strftime)
        with mock.patch.object(demo, "time", own):  # its own one, other threads go on sleeping as usual
            sco._stream(["acp", "jobs", "stream-logs", "--workspace-name=demo-ws", name], on_text,
                        lambda: clock[0] >= stop_at)
        return out

    def test_stream(self):
        job, clock = self.job("reward"), [NOW]
        sco = fake(lambda: clock[0], latency=0.2)
        out = self.stream(sco, job.name, NOW + 60, clock)
        self.assertGreaterEqual(out[0][0], NOW + 2)  # like the real tool: first nothing, then a lot
        self.assertLess(out[0][0], NOW + 3)
        self.assertGreater(out[0][1].count(b"\n"), 900)
        self.assertGreater(len(out), 8)
        text = b"".join(data for _, data in out).decode("utf-8")
        log = demo.JobLog(job)
        self.assertEqual(text, log.tail(out[0][0]) + log.between(out[0][0], out[-1][0]))
        self.assertGreaterEqual(clock[0], NOW + 60)

    def test_stream_ends_with_the_job(self):
        job = next(j for j in running() if j.cards and j.end_state == "SUCCEEDED")
        clock = [job.end - 5]
        self.stream(fake(lambda: clock[0]), job.name, job.end + 1000, clock)
        self.assertLess(clock[0], job.end + 1)

    def test_stream_of_a_job_that_does_not_run(self):
        queued = next(j for j in WORLD.jobs(NOW, NOW) if j.state_at(NOW) and j.state_at(NOW)[0] == "STARTING")
        for name in (queued.name, "pt-nosuchjob"):
            with self.assertRaises(ScoError) as ctx:
                self.stream(fake(), name, NOW + 5, [NOW])
            self.assertEqual(ctx.exception.kind, "not_found")

    def test_through_the_checked_function(self):
        stream = fake().stream_logs("demo-ws", self.job("eval", 0).name)
        try:
            data = b""
            for _ in range(150):  # a machine can be busy; usually the first one has it
                data += stream.read(timeout=0.2) or b""
                if b"loading weights" in data:
                    break
            self.assertIn(b"loading weights", data)
        finally:
            stream.close()


def scheduler_files(now):
    """``{line: content}``: the status files that my three schedulers would write at ``now``."""
    files = {x["line"]: {"at": x["at"], "project": x["line"], "template": x["template"], "jobs": {},
                         "workspace": demo.DEMO_WORKSPACE} for x in demo.demo_pool(WORLD, now)["lines"]}
    for job in running(now):
        line, is_node, slot = job.display.partition("-node-")
        if not is_node:
            continue
        lent = [(other, a, b) for other, a, b in demo._lent(job, line) if a <= now]
        serving = next((other for other, a, b in lent if now < b), None)
        if lent:  # only nodes that have served another line are listed
            files[line]["jobs"][job.name] = {
                "slot": slot, "state": "RUNNING", "serving": serving, "debug": False, "end": None, "end_state": None,
                "serves": {other: [a, min(b, now)] for other, a, b in lent}}
        if job.quota == "RESERVED":  # the record of the card names its own line, too
            files[line]["card"] = {"job": job.name, "serving": serving or line, "since": job.created, "slot": slot,
                                   "state": "RUNNING"}
    return files


class PoolTests(unittest.TestCase):
    LINES = ["agent", "eval", "rm"]

    def test_the_real_reader_says_the_same(self):
        cards = collections.Counter()
        for t in hours(6, 5 * HOUR):
            with tempfile.TemporaryDirectory() as d:
                for line, content in scheduler_files(t).items():
                    with open(os.path.join(d, line + ".json"), "w", encoding="utf-8") as f:
                        json.dump(content, f)
                pool = demo.demo_pool(WORLD, t)
                self.assertEqual(pool, read_pool(d, demo.DEMO_WORKSPACE, t))
            cards[bool(pool["standard"] and pool["standard"]["serving"])] += 1
        self.assertEqual(set(cards), {True, False})  # the standard card was seen in both hands

    def test_shape(self):
        lent, pairs, slots, turns = [], set(), set(), set()
        for t in hours(6, 5 * HOUR):
            pool = demo.demo_pool(WORLD, t)
            self.assertEqual(set(pool), {"lines", "jobs", "standard"})
            now = {j.name: j for j in WORLD.jobs(t, t) if j.running_at(t)}
            lines = {x["line"]: x for x in pool["lines"]}
            self.assertEqual(list(lines), self.LINES)
            for x in pool["lines"]:
                self.assertEqual(set(x), {"line", "at", "template", "lends", "borrows"})
                self.assertTrue(t - 1800 < x["at"] <= t)
            serving = [j["serving"] for j in pool["jobs"].values() if j["serving"]]
            self.assertEqual({k: x["borrows"] for k, x in lines.items()}, {k: serving.count(k) for k in lines})
            self.assertEqual(sum(x["lends"] for x in pool["lines"]), len(serving))
            self.assertEqual(lines["eval"]["lends"], 0)  # it has no nodes
            for name, j in pool["jobs"].items():
                self.assertEqual(set(j), {"owner", "serving", "since", "slot"})
                self.assertTrue(now[name].display.startswith(j["owner"] + "-node-" + j["slot"]))
                self.assertIn(j["serving"], set(lines) - {j["owner"]} | {None})
                self.assertEqual(j["since"] is None, j["serving"] is None)
                if j["serving"]:
                    self.assertTrue(now[name].start < j["since"] <= t)
                    pairs.add((j["owner"], j["serving"]))
                slots.add(j["slot"])
            card = pool["standard"]
            if card:
                self.assertEqual(set(card), {"job", "owner", "serving", "since"})
                self.assertEqual(now[card["job"]].quota, "RESERVED")
                self.assertTrue(card["since"] is None or now[card["job"]].start < card["since"] <= t)
                if card["serving"]:
                    self.assertEqual(card["since"], pool["jobs"][card["job"]]["since"])
                turns.add((bool(card["serving"]), card["since"] is not None))
                self.assertIn(card["serving"], set(lines) - {card["owner"]} | {None})
            lent.append(len(serving))
        self.assertEqual(pairs, {("agent", "rm"), ("rm", "agent"), ("agent", "eval"), ("rm", "eval")})
        self.assertGreater(sum(1 for n in lent if n), 0.9 * len(lent))
        self.assertLessEqual(max(lent), 18)
        self.assertIn("r1", slots)
        self.assertEqual(turns, {(False, False), (True, True), (False, True)})  # the card's first line, another, back

    def test_the_same_again(self):
        self.assertEqual(demo.demo_pool(WORLD, NOW), demo.demo_pool(demo.DemoWorld(), NOW))

    def test_a_card_is_lent_for_a_while(self):
        nodes = [(j, demo._line_of(j)) for j in WORLD.jobs(NOW) if demo._line_of(j) and j.cancel_at is None]
        self.assertGreater(len(nodes), 500)
        times = collections.Counter()
        for job, line in nodes:
            lent = demo._lent(job, line)
            times[job.habit, len(lent)] += 1
            self.assertEqual(len({other for other, _, _ in lent} | {line}), len(lent) + 1)  # each line once
            free = job.start  # at home first, and for a moment before it goes to the next one
            for other, a, b in lent:
                self.assertIn(other, self.LINES)
                self.assertTrue(free < a < b <= job.end, (free, a, b, job.end))
                free = b
        for habit in ("agent-node", "rm-node", "standard"):
            self.assertTrue(times[habit, 1] and times[habit, 2], times)
            self.assertEqual(times[habit, 0] == 0, habit == "standard")  # my standard card always changes hands

    def test_the_pairs_change_over_the_day(self):
        """In every eight hours there is more than one pair, and it is not the same one that leads all day."""
        first = set()
        for begin in hours(6, 8 * HOUR):
            some = collections.Counter()
            for t in [begin + 1200 * i for i in range(24)]:
                some.update((j["owner"], j["serving"]) for j in demo.demo_pool(WORLD, t)["jobs"].values() if j["serving"])
            self.assertGreaterEqual(len(some), 2, some)
            first.add(some.most_common(1)[0][0])
        self.assertGreaterEqual(len(first), 3)


if __name__ == "__main__":
    unittest.main()
