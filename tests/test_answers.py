import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from _util import NOW

from scpanel import analytics, answers, model
from scpanel.answers import KEEP_S, MAX_KEPT, Answers, Cache, coverage_from
from scpanel.config import ConfigStore
from scpanel.projects import Grouper
from scpanel.store import Store

ME, YOU = "L900000001", "L900000002"
HOUR, DAY = 3600.0, 86400.0


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.now, self.made = [100.0], []
        self.cache = Cache(clock=lambda: self.now[0])

    def value(self, key):
        def make():
            self.made.append(key)
            return {"key": key, "n": len(self.made)}
        return self.cache.get(key, make).value()

    def test_made_once_for_a_while(self):
        self.assertIs(self.value("a"), self.value("a"))
        self.value("b")
        self.now[0] += KEEP_S - .1
        self.value("a")
        self.assertEqual(self.made, ["a", "b"])
        self.now[0] += .1
        self.assertEqual(self.value("a")["n"], 3)

    def test_the_same_as_json(self):
        kept = self.cache.get("a", lambda: {"名": [1, None, 2.5]})
        self.assertEqual(kept.text(), '{"名":[1,null,2.5]}'.encode("utf-8"))
        self.assertIs(kept.text(), kept.text())
        self.assertIs(self.cache.get("a", None), kept)

    def test_not_more_than_there_is_room_for(self):
        for i in range(MAX_KEPT + 6):
            self.value(i)
        self.assertEqual(len(self.cache._kept), MAX_KEPT)
        self.value(MAX_KEPT + 5)  # the newest are there, the oldest had to go
        self.assertEqual(len(self.made), MAX_KEPT + 6)
        self.value(0)
        self.assertEqual(len(self.made), MAX_KEPT + 7)
        self.now[0] += KEEP_S
        self.value("x")
        self.assertEqual(list(self.cache._kept), ["x"])

    def test_large_answers(self):
        with mock.patch.object(answers, "MAX_BYTES", 1000):
            for key in "abcdef":
                self.assertEqual(len(self.cache.get(key, lambda: "x" * 398).text()), 400)
                self.assertLessEqual(sum(kept.size() for kept in self.cache._kept.values()), 1400)
            self.assertEqual(list(self.cache._kept), ["d", "e", "f"])
            self.assertEqual(len(self.cache.get("g", lambda: "x" * 5000).text()), 5002)  # too large, but an answer
            self.assertIs(self.cache.get("g", None).text(), self.cache.get("g", None).text())
            self.cache.get("h", dict)
            self.assertEqual(list(self.cache._kept), ["h"])

    def test_objects_are_not_kept_beside_their_text(self):
        kept = self.cache.get("a", lambda: self.made.append("a") or {"n": [1, 2]})
        value = kept.value()
        self.assertIs(kept.value(), value)
        self.assertEqual((kept.text(), kept.text(), self.made), (b'{"n":[1,2]}', b'{"n":[1,2]}', ["a"]))
        self.assertIsNone(kept._value)
        self.assertEqual((kept.value(), self.made), (value, ["a", "a"]))  # it can still be asked for

    def test_one_that_failed_is_tried_again(self):
        def fail():
            raise ZeroDivisionError
        with self.assertRaises(ZeroDivisionError):
            self.cache.get("a", fail).value()
        # Somebody else asks for the same: what failed is not kept as an answer.
        with self.assertRaises(ZeroDivisionError):
            self.cache.get("a", lambda: 5).value()
        self.cache.clear()
        self.assertEqual(self.cache.get("a", lambda: 5).value(), 5)

    def test_the_others_wait_for_the_first(self):
        begun, go, got = threading.Event(), threading.Event(), []

        def make():
            begun.set()
            go.wait(10)
            self.made.append("a")
            return {}
        threads = [threading.Thread(target=lambda: got.append(self.cache.get("a", make).text())) for _ in range(5)]
        threads[0].start()
        self.assertTrue(begun.wait(10))
        for t in threads[1:]:
            t.start()
        self.value("b")  # nobody who wants something else waits
        self.assertEqual(self.made, ["b"])
        go.set()
        for t in threads:
            t.join(10)
        self.assertEqual((self.made, got), (["b", "a"], [b"{}"] * 5))


class AnswersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = ConfigStore(os.path.join(self.tmp.name, "config.json"))
        self.cfg.update({"workspace": "demo-ws", "user_name": ME})
        self.store = Store(os.path.join(self.tmp.name, "panel.db"))
        self.addCleanup(self.store.close)
        self.now, self.tick = [NOW], [0.0]
        self.answers = Answers(self.cfg, self.store, lambda: self.now[0], Cache(clock=lambda: self.tick[0]))
        for i in range(3):
            self.add("pt-a%d" % i, "agent-%d" % i, 5 + i, 4)
        self.add("pt-b0", "agent-9", 9, 8, 1, phase="failed", gpus=2)
        self.add("pt-y0", "rm-1", 5, 4, user=YOU)
        self.store.kv_set("ws:coverage_from", NOW - 3 * DAY)

    def add(self, name, label, created, started=None, ended=None, phase=None, user=ME, gpus=1):
        """A job; the times are hours ago."""
        def at(hours):
            return None if hours is None else NOW - hours * HOUR
        phase = phase or ("running" if started is not None else "queued")
        job = {"name": name, "uid": "u-" + name, "display_name": label, "user": user, "cluster": "gpu-cluster-a",
               "cluster_display": "gpu_cluster_a", "quota": "SPOT", "gpus": gpus, "mig": 0, "nodes": 1,
               "state": phase.upper(), "phase": phase, "created": at(created), "started": at(started),
               "completed": at(ended), "suspended": None, "updated": at(ended) or at(started) or at(created),
               "maybe_preempted": phase == "failed"}
        self.store.upsert_jobs([job], seen=NOW)
        return model.job_key(job)

    def fit(self, rules=()):
        g = Grouper(rules)
        g.fit(self.store.runs_since(0, ME), NOW)
        self.answers.renew(g)

    def names(self, answer):
        return [row[answer["fields"].index("name")] for row in answer["rows"]]

    def test_each_reads_what_it_needs(self):
        self.fit()
        runs = self.answers.value("runs", hours=24, scope="mine")
        self.assertEqual(sorted(self.names(runs)), ["pt-a0", "pt-a1", "pt-a2", "pt-b0"])
        self.assertEqual(len(self.answers.value("runs", hours=24, scope="all")["rows"]), 5)
        series = self.answers.value("series", hours=6, by="cluster", scope="all")
        self.assertEqual((series["groups"][0]["values"][-1], series["queued"][-1]), (4, 0))
        self.assertEqual(self.answers.value("series", hours=6, by="project", scope="mine")["groups"][0]["values"][0], 2)
        usage = self.answers.value("usage", days=2)
        self.assertEqual((usage["coverage_from"], usage["totals"]["gpu_hours"]), (int(NOW - 3 * DAY), 26))
        self.assertEqual([usage["totals"][k] for k in ("failed", "never_started", "reclaimed", "stopped")], [0, 0, 1, 0])
        spot = self.answers.value("spot", hours=72)
        self.assertEqual((spot["clusters"][0]["running_gpus"], spot["clusters"][0]["mine_gpus"]), (4, 3))
        self.assertEqual(self.answers.value("spot")["hours"], answers.SPOT_HOURS)
        # Four asked for one card, and one for two.
        for told in (self.answers.value("forecast")["whatif"], spot["clusters"][0]["waits"]):
            self.assertEqual([(w["gpus"], w["n"]) for w in told], [(1, 4), (2, 1), (4, 0), (8, 0)])
        self.store.add_gpu_samples(NOW - 60, [("pt-a0:u-pt-a0|w0", 0, "pt-a0:u-pt-a0", 70, 50, 60, 500)])
        cards = self.answers.value("matrix", hours=6)["cards"]
        self.assertEqual(sorted((c["job"], c["util"][-1]) for c in cards), [("pt-a0", 70), ("pt-a1", None), ("pt-a2", None)])
        self.assertEqual(len(self.answers.value("matrix", hours=6, ended=True)["cards"]), 3)
        self.assertNotIn("temps", cards[0])
        self.assertEqual([c["temps"][-1] for c in self.answers.value("matrix", hours=6, more=True)["cards"]
                          if c["job"] == "pt-a0"], [60])
        self.assertIn("agent", self.answers.value("report", days=2)["markdown"])

    def test_what_my_runs_made_of_their_cards(self):
        """From everything that is stored of them, however short the range is."""
        for hours in (3.5, 2, .1):
            self.store.add_gpu_samples(NOW - hours * HOUR, [
                ("pt-a0:u-pt-a0|w%d" % w, 0, "pt-a0:u-pt-a0", 40 * w + hours, 50, 60, 500) for w in range(2)])
        self.add("pt-y1", "rm-2", 200, 100, user=YOU)
        for hours, scope in ((1, "mine"), (24, "mine"), (24, "all")):
            with mock.patch.object(self.store, "gpu_use_since", wraps=self.store.gpu_use_since) as use:
                out = self.answers.value("runs", hours=hours, scope=scope)
            i = [out["fields"].index(f) for f in ("name", "util", "samples")]
            rows = {row[i[0]]: (row[i[1]], row[i[2]]) for row in out["rows"]}
            self.assertEqual((rows["pt-a0"], rows["pt-a1"]), ((21.9, 6), (None, 0)), (hours, scope))
            self.assertEqual(use.call_count, 1)
        self.assertEqual((rows["pt-y0"], rows["pt-y1"]), ((None, None), (None, None)))

    def test_since_when_a_card_does_not_compute(self):
        """The same on every page, and only what does not compute is looked up."""
        self.add("pt-c0", "agent-9", 31, 30)
        for i in range(0, 30 * 12):
            low = i / 12.0 < 12.6
            self.store.add_gpu_samples(NOW - 60 - i * 300, [
                ("pt-c0:u-pt-c0|w0", 0, "pt-c0:u-pt-c0", 0 if low else 90, 50, 60, 500),
                ("pt-a0:u-pt-a0|w0", 0, "pt-a0:u-pt-a0", 80, 50, 60, 500)])
        for hours in (1, 6, 24, 72):
            with mock.patch.object(self.store, "gpu_samples_since", wraps=self.store.gpu_samples_since) as read:
                cards = {c["job"]: c for c in self.answers.value("matrix", hours=hours)["cards"]}
            c = cards["pt-c0"]
            self.assertEqual((c["state"], c["low_since"], c["longer"]), ("stall", NOW - 60 - 151 * 300, False), hours)
            self.assertEqual(cards["pt-a0"]["state"], "ok")
            asked = [call[0][1] for call in read.call_args_list if len(call[0]) > 1]
            self.assertEqual(asked, ["pt-c0:u-pt-c0"] if hours < 13 else [], hours)

    def test_a_wave_that_began_before_the_window(self):
        """Its first losses lie before the window, and the runs that were lost then are read as well."""
        for hours in (6, 168):
            for i, minutes in enumerate((70, 66, 62, 58, 54)):
                ended = hours + (minutes - 60) / 60.0
                self.add("pt-w%d-%d" % (hours, i), "x-1", ended + 9, ended + 8, ended, phase="failed", user=YOU)
        for name, hours in (("runs", 6), ("runs", 168), ("spot", 168)):
            args = {"scope": "mine"} if name == "runs" else {}
            waves = self.answers.value(name, hours=hours, **args)["waves"]
            self.assertEqual((waves[0]["gpus"], waves[0]["t"]), (5, NOW - (hours * 60 + 10) * 60), (name, hours))

    def test_the_text_is_the_same_answer(self):
        self.assertEqual(json.loads(self.answers.text("runs", hours=24, scope="mine")),
                         self.answers.value("runs", hours=24, scope="mine"))

    def test_kept_until_there_is_something_new(self):
        first = self.answers.value("runs", hours=24, scope="mine")
        self.add("pt-new", "agent-7", 1)
        self.assertIs(self.answers.value("runs", scope="mine", hours=24), first)
        self.assertNotEqual(self.names(self.answers.value("runs", hours=23, scope="mine")), self.names(first))
        self.answers.renew()
        self.assertIn("pt-new", self.names(self.answers.value("runs", hours=24, scope="mine")))

    def test_settings_count_at_once(self):
        self.assertEqual(len(self.answers.value("runs", hours=24, scope="all")["rows"]), 5)
        self.cfg.update({"show_other_users": False})
        self.assertEqual(len(self.answers.value("runs", hours=24, scope="all")["rows"]), 4)
        self.cfg.update({"user_name": YOU})
        self.assertEqual(self.names(self.answers.value("runs", hours=24, scope="mine")), ["pt-y0"])
        self.cfg.update({"user_name": ""})
        self.assertEqual(self.answers.value("runs", hours=24, scope="mine")["rows"], [])
        self.assertEqual(self.answers.value("matrix", hours=6)["cards"], [])
        self.assertEqual(self.answers.value("usage", days=2)["totals"]["gpu_hours"], None)

    def test_a_report_looks_at_the_clusters_as_far_as_the_runs_go(self):
        with mock.patch.object(analytics, "spot_answer", wraps=analytics.spot_answer) as spot:
            self.answers.value("report", days=7)
            self.answers.value("report", days=30)
        week = analytics.report_hours(NOW, analytics.span_of(NOW, 7), 14)
        self.assertEqual([(c[0][2], c[0][3]) for c in spot.call_args_list], [(NOW, week), (NOW, 336)])

    def test_a_month_or_some_days(self):
        """Usage and report know the same ways to say which days."""
        first, last = (analytics.day_name(NOW - n * DAY) for n in (3, 1))
        for which in ({"month": analytics.day_name(NOW)[:7]}, {"first": first, "last": last}, {"days": 3}):
            usage, report = self.answers.value("usage", **which), self.answers.value("report", **which)
            self.assertEqual([usage[k] for k in ("days", "from", "to")], [report[k] for k in ("days", "from", "to")])
            self.assertEqual(usage["from"], analytics.day_start(NOW, -3 if "first" in which else 1 - usage["days"]))
        self.assertEqual(self.answers.value("usage", first=first, last=last)["totals"]["runs"], 0)
        for which in ({"month": "2026-13"}, {"month": "2999-01"}, {"first": last, "last": first},
                      {"first": first, "last": None}):
            for name in ("usage", "report"):
                with self.assertRaises(ValueError):
                    self.answers.value(name, **which)

    def test_a_report_of_days_that_are_over(self):
        """The clusters are told as they were then: what came later is not there."""
        for i in range(6):
            self.add("pt-w%d" % i, "x-1", 50, 40, 36 + i / 100.0, phase="failed", user=YOU)
            self.add("pt-v%d" % i, "x-1", 9, 8, 7, phase="failed", user=YOU, gpus=2)
        day = analytics.day_name(NOW - 36 * HOUR)
        with mock.patch.object(analytics, "spot_answer", wraps=analytics.spot_answer) as spot:
            text = self.answers.value("report", first=day, last=day)["markdown"]
        end = analytics.span_of(NOW, first=day, last=day).end
        self.assertEqual([(c[0][2], c[0][3]) for c in spot.call_args_list], [(end, 24)])
        self.assertIn("- 1 次，收回 6 张，没有我的。", text)
        # Longer ago than the runs are kept.
        self.assertNotIn("集群", self.answers.value("report", first="2026-01-01", last="2026-01-07")["markdown"])

    def test_a_report_says_how_far_it_sees(self):
        """Everybody's runs are known for three days, and mine only while it is known who I am."""
        for i in range(6):
            self.add("pt-w%d" % i, "x-1", 30, 20, 10, phase="failed", user=YOU)
        text = self.answers.value("report", days=7)["markdown"]
        self.assertIn("- 近 3 天有 1 次，收回 6 张，没有我的。", text)
        self.assertIn("所有人的闲时卡，近 3 天。没被收回的比例里，跑完和停掉的只算到结束那一刻。", text)
        self.cfg.update({"user_name": ""})
        text = self.answers.value("report", days=7)["markdown"]
        self.assertIn("- 近 3 天有 1 次，收回 6 张。", text)
        self.assertNotIn("我的", text)
        self.store.kv_set("ws:coverage_from", None)
        self.answers.renew()
        self.assertNotIn("回收潮", self.answers.value("report", days=7)["markdown"])

    def test_coverage(self):
        def since():
            return coverage_from(self.store, self.cfg.get(), NOW)
        self.assertEqual(since(), NOW - 3 * DAY)
        self.cfg.update({"retention_days": 2})
        self.assertEqual(since(), NOW - 2 * DAY)
        self.store.kv_set("ws:coverage_from", None)
        self.assertIsNone(since())
        self.store.kv_set("ws:coverage_from", NOW)
        self.cfg.update({"workspace": ""})
        self.assertIsNone(since())

    # ------------------------------------------------- runs nobody knows the end of

    def rounds(self, *minutes):
        """Rounds that read the list of active runs well, so many minutes ago."""
        for m in minutes:
            self.store.add_history({"t": NOW - m * 60})
        self.answers.renew()

    def lose(self, name, created, started, seen):
        """A run that is stored as at work, or in the queue, and was listed for the last time ``seen`` hours ago."""
        key = self.add(name, "agent-9", created, started)
        self.store.upsert_jobs([self.store.get_run(key)[0]], seen=NOW - seen * HOUR)
        return key

    def told(self, name, hours=24):
        """The phase of a run in /api/runs, and how many hours ago it was started and over; None when it is not there."""
        out = self.answers.value("runs", hours=hours, scope="mine")
        for row in out["rows"]:
            row = dict(zip(out["fields"], row))
            if row["name"] == name:
                return (row["phase"],) + tuple(None if row[k] is None else round((NOW - row[k]) / HOUR, 2)
                                               for k in ("started", "ended"))

    def test_a_run_that_nobody_hears_of(self):
        """It has left the list, and what became of it could not be asked: it does not go on for ever."""
        def figures():
            series = self.answers.value("series", hours=6, by="cluster", scope="mine")["groups"][0]["values"]
            usage = self.answers.value("usage", days=2)["totals"]
            return (self.told("pt-c0"), series[-1], self.answers.value("spot")["clusters"][0]["mine_gpus"],
                    [usage[k] for k in ("gpu_hours", "failed", "reclaimed", "stopped")])
        key = self.lose("pt-c0", 5, 4, 1)
        running, lost = (("running", 4, None), 4, 4, [30, 0, 1, 0]), (("unknown", 4, 1), 3, 3, [29, 0, 1, 1])
        self.rounds(60)
        self.assertEqual(figures(), running)
        self.rounds(59, 50, 45)
        self.assertEqual((figures(), self.answers.history(key)["job"]["phase"]), (running, "running"))
        self.rounds(43.9)
        self.assertEqual(figures(), lost)
        out = self.answers.history(key)
        self.assertEqual([out["job"][k] for k in ("phase", "completed", "run_s", "wait_s", "maybe_preempted")],
                         ["unknown", NOW - HOUR, 3 * HOUR, HOUR, False])
        rows = {row[1]: row[out["siblings"]["fields"].index("ended")] for row in out["siblings"]["rows"]}
        self.assertEqual((rows["pt-c0"], self.answers.history("pt-a0:u-pt-a0")["job"]["phase"]), (NOW - HOUR, "running"))
        # It stays so, and the rounds need not be looked through again.
        with mock.patch.object(self.store, "history_steps") as read:
            self.answers.renew()
            self.assertEqual((figures(), read.call_count), (lost, 0))
        # When the list has it again it goes on, and a later answer of the platform counts as well.
        self.lose("pt-c0", 5, 4, 0)
        self.answers.renew()
        self.assertEqual(self.told("pt-c0"), ("running", 4, None))
        self.store.upsert_jobs([dict(self.store.get_run(key)[0], phase="failed", state="FAILED", completed=NOW - 2 * HOUR,
                                     updated=NOW)], seen=NOW)
        self.answers.renew()
        self.assertEqual((self.told("pt-c0"), self.answers.history(key)["job"]["phase"]), (("failed", 4, 2), "failed"))

    def test_what_went_while_the_panel_was_closed(self):
        """The first list without it is enough: a panel that is opened again does not count all of yesterday's runs."""
        self.lose("pt-c0", 5, 4, 1)
        self.lose("pt-c1", 5, 4, .3)
        self.rounds(60, 18)
        self.assertEqual([self.told(name) for name in ("pt-c0", "pt-c1")], [("unknown", 4, 1), ("running", 4, None)])
        self.rounds(4)  # 14 minutes without a look: as after a round or two that failed
        self.assertEqual(self.told("pt-c1"), ("running", 4, None))
        self.lose("pt-c2", 5, 4, .3)
        self.lose("pt-c1", 5, 4, 0)
        self.rounds(2.9, 0)
        self.assertEqual([self.told(name) for name in ("pt-c1", "pt-c2")], [("running", 4, None)] * 2)

    def test_requests_that_nobody_hears_of(self):
        """One in the queue leaves it, and what was lost before a window is not in it."""
        self.lose("pt-q0", 5, None, 1)
        self.lose("pt-old", 60, 50, 30)
        self.rounds(29 * 60, 20 * 60, 40, 0)
        self.assertEqual((self.told("pt-q0"), self.told("pt-old")), (("unknown", None, 1), None))
        self.assertEqual(self.told("pt-old", 48), ("unknown", 50, 30))
        self.assertEqual(self.answers.value("forecast")["jobs"], [])
        self.assertEqual([r.name for r in self.answers.runs_since(NOW - 24 * HOUR, YOU)], ["pt-y0"])

    def test_a_state_nobody_knows(self):
        """An older panel took such a state for the end of the run, which had just begun then."""
        self.add("pt-u0", "agent-9", 5, 4, phase="unknown")
        self.add("pt-u1", "agent-9", 5, None, phase="unknown")
        self.add("pt-u2", "agent-9", 5, 4, 4, phase="unknown")  # the platform said when it ended
        self.assertEqual([self.told("pt-u%d" % i) for i in range(3)],
                         [("unknown", 4, 0), ("unknown", None, 0), ("unknown", 4, 4)])

    # ---------------------------------------------------------------- one run

    def test_history_of_a_run(self):
        self.fit([{"id": "rl", "name": "强化学习", "prefixes": ["agent"]}])
        key = self.add("pt-c0", "agent-9", 3, 2)
        self.store.add_gpu_samples(NOW - 60, [(key + "|w0", 0, key, 70, 50, 60, 500), ("x|w0", 0, "x", 1, 1, 1, 1)])
        self.store.add_event(NOW - 2 * HOUR, "info", "job_running", "任务开始运行", job="pt-c0")
        self.store.add_event(NOW - 2 * HOUR, "info", "job_running", "任务开始运行", job="pt-a0")
        out = self.answers.history(key)
        self.assertEqual((out["job"]["project"], out["job"]["run_s"], out["job"]["wait_s"]), ("rl", 7200, 3600))
        self.assertEqual((len(out["cards"]), len(out["events"])), (1, 1))
        self.assertEqual(self.names(out["siblings"]), ["pt-c0", "pt-b0"])
        self.assertIsNone(self.answers.history("pt-c0:other"))

    def test_what_others_lost_when_a_run_was_taken_back(self):
        for i, minutes in enumerate((-6, -4, 4, 6)):
            self.add("pt-w%d" % i, "x-1", 9, 8, 1 + minutes / 60.0, phase="failed", user=YOU, gpus=2)

        def near(key="pt-b0:u-pt-b0"):
            return self.answers.history(key)["job"]["near"]
        with mock.patch.object(self.store, "runs_since", wraps=self.store.runs_since) as read:
            self.assertEqual(near(), 4)
            # Nobody else's runs are read for one that is still there, or that is not mine.
            self.assertEqual((near("pt-a0:u-pt-a0"), near("pt-w0:u-pt-w0")), (None, None))
        self.assertEqual([c[0] for c in read.call_args_list], [(NOW - HOUR - 300,), (0, ME), (0, ME), (0, YOU)])
        out = self.answers.value("runs", hours=24, scope="mine")
        rows = {row[1]: row[out["fields"].index("near")] for row in out["rows"]}
        self.assertEqual((rows["pt-b0"], rows["pt-a0"]), (4, None))
        self.cfg.update({"show_other_users": False})
        self.assertIsNone(near())
        self.assertEqual({row[-1] for row in self.answers.value("runs", hours=24, scope="mine")["rows"]}, {None})
        self.cfg.update({"show_other_users": True})
        self.store.kv_set("ws:coverage_from", None)
        self.assertIsNone(near())

    def test_history_of_somebody_else(self):
        out = self.answers.history("pt-y0:u-pt-y0")
        self.assertEqual((out["job"]["mine"], out["job"]["project"]), (False, None))
        self.cfg.update({"show_other_users": False})
        self.assertIsNone(self.answers.history("pt-y0:u-pt-y0"))
        self.cfg.update({"user_name": ""})
        self.assertIsNone(self.answers.history("pt-a0:u-pt-a0"))


if __name__ == "__main__":
    unittest.main()
