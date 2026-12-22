import os
import unittest

from _util import NOW

from scpanel import metrics

H = 3600.0


def job(name, phase, cluster="gpu-cluster-a", quota="SPOT", gpus=1, user="L900000001",
        created=None, started=None, completed=None, suspended=None, maybe_preempted=False, mine=None):
    return {"name": name, "phase": phase, "cluster": cluster, "cluster_display": cluster.replace("-", "_"),
            "quota": quota, "gpus": gpus, "user": user, "mine": user == "L900000001" if mine is None else mine,
            "created": created, "started": started, "completed": completed, "suspended": suspended,
            "updated": completed or suspended or started or created, "maybe_preempted": maybe_preempted,
            "wait_s": None, "run_s": None}


class PercentileTests(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(metrics.percentile([1, 2, 3, 4], 50), 2.5)
        self.assertAlmostEqual(metrics.percentile([1, 2, 3, 4], 90), 3.7)
        self.assertEqual(metrics.percentile([7], 90), 7.0)
        self.assertIsNone(metrics.percentile([], 50))
        self.assertEqual(metrics.percentile([5, None, 1], 50), 3.0)

    def test_a_share_as_text(self):
        self.assertEqual([metrics.pct_text(x) for x in (0, .4, 72.5, 95.454, 99.5, 104)],
                         ["0%", "0%", "73%", "95%", "100%", "104%"])

    def test_wait_block_histogram_edges(self):
        vals = [0, 4.9, 5, 14, 15, 29, 30, 59, 60, 119, 120, 239, 240, 479, 480, 1000]
        block = metrics.wait_block([(v, 1) for v in vals])
        self.assertEqual(block["n"], 16)
        self.assertEqual([b["n"] for b in block["hist"]], [2, 2, 2, 2, 2, 2, 2, 2])
        self.assertEqual([(b["lo"], b["hi"]) for b in block["hist"]],
                         [(0, 5), (5, 15), (15, 30), (30, 60), (60, 120), (120, 240), (240, 480), (480, None)])
        self.assertEqual(block["max"], 1000.0)
        self.assertEqual(set(block), {"n", "p50", "p90", "mean", "max", "hist", "by_gpus"})

    def test_wait_block_by_gpus(self):
        block = metrics.wait_block([(10, 1), (20, 1), (30, 4), (5, 0)])
        self.assertEqual(list(block["by_gpus"]), ["0", "1", "4"])
        self.assertEqual(block["by_gpus"]["1"], {"n": 2, "p50": 15.0, "p80": 18.0, "p90": 19.0})

    def test_empty_block(self):
        block = metrics.wait_block([])
        self.assertEqual((block["n"], block["p50"], block["mean"], block["max"]), (0, None, None, None))
        self.assertEqual(sum(b["n"] for b in block["hist"]), 0)


class GpuHoursTests(unittest.TestCase):
    def test_overlap(self):
        start, end = NOW - 24 * H, NOW
        partly = job("a", "succeeded", gpus=2, created=NOW - 31 * H, started=NOW - 30 * H, completed=NOW - 20 * H)
        self.assertAlmostEqual(metrics.gpu_hours(partly, start, end, NOW), 8.0)
        running = job("b", "running", gpus=4, created=NOW - 3 * H, started=NOW - 2 * H)
        self.assertAlmostEqual(metrics.gpu_hours(running, start, end, NOW), 8.0)
        before = job("c", "failed", gpus=8, created=NOW - 40 * H, started=NOW - 39 * H, completed=NOW - 30 * H)
        self.assertEqual(metrics.gpu_hours(before, start, end, NOW), 0.0)
        never = job("d", "stopped", gpus=8, created=NOW - 5 * H, suspended=NOW - 4 * H)
        self.assertEqual(metrics.gpu_hours(never, start, end, NOW), 0.0)
        stopped = job("e", "stopped", gpus=1, created=NOW - 5 * H, started=NOW - 4 * H, suspended=NOW - 1 * H)
        self.assertAlmostEqual(metrics.gpu_hours(stopped, start, end, NOW), 3.0)
        cpu = job("f", "running", gpus=0, created=NOW - 5 * H, started=NOW - 4 * H)
        self.assertEqual(metrics.gpu_hours(cpu, start, end, NOW), 0.0)


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.jobs = [
            job("r1", "running", gpus=2, created=NOW - 3 * H, started=NOW - 2 * H),
            job("r2", "running", quota="RESERVED", gpus=1, created=NOW - 2 * H, started=NOW - H),
            job("r3", "running", cluster="gpu-cluster-b", gpus=8, user="L900000002",
                created=NOW - 5 * H, started=NOW - 4 * H),
            job("q1", "queued", gpus=4, created=NOW - 30 * 60),
            job("q2", "queued", cluster="gpu-cluster-b", gpus=1, user="L900000003", created=NOW - 90 * 60),
            job("q3", "queued", cluster="debug-cluster-a", quota="RESERVED", gpus=1, user="L900000003",
                created=NOW - 10 * 60),
            job("s1", "starting", gpus=1, user="L900000002", created=NOW - 20 * 60),
            job("rc", "recovering", gpus=1, user="L900000002", created=NOW - 9 * H, started=NOW - 8 * H),
            job("done", "succeeded", gpus=1, created=NOW - 6 * H, started=NOW - 5 * H, completed=NOW - 30 * 60),
            job("pre", "failed", gpus=1, created=NOW - 3 * H, started=NOW - 2 * H, completed=NOW - 50 * 60,
                maybe_preempted=True),
            job("old", "succeeded", gpus=1, created=NOW - 50 * H, started=NOW - 49 * H, completed=NOW - 48 * H),
        ]

    def test_ws(self):
        ws = metrics.summarize_ws(self.jobs)
        # The one that is being recovered still has its GPU.
        self.assertEqual((ws["running_jobs"], ws["running_gpus"]), (4, 12))
        # The one that is starting still waits for its GPUs.
        self.assertEqual((ws["queued_jobs"], ws["queued_gpus"]), (4, 7))
        self.assertEqual((ws["starting_jobs"], ws["starting_gpus"]), (1, 1))
        self.assertEqual(ws["recovering_jobs"], 1)
        self.assertEqual(ws["active_users"], 3)
        self.assertEqual((ws["spot_running_gpus"], ws["reserved_running_gpus"]), (11, 1))
        self.assertEqual((ws["spot_queued_gpus"], ws["reserved_queued_gpus"]), (6, 1))

    def test_what_counts_as_running(self):
        """As the pages count, and /api/runs and /api/series: from its start until it is over a job has
        its GPUs, before that it waits for them."""
        has = {"running": 1, "recovering": 2, "stopping": 4}
        waits = {"queued": 8, "starting": 16, "stopping": 32}  # the last one is deleted before it started
        for quota, first in (("SPOT", "spot"), ("RESERVED", "reserved")):
            jobs = [job(p, p, gpus=g, quota=quota, created=NOW - H, started=NOW - 60) for p, g in has.items()]
            jobs += [job("w-" + p, p, gpus=g, quota=quota, created=NOW - H) for p, g in waits.items()]
            jobs.append(job("over", "succeeded", gpus=64, quota=quota, created=NOW - H, started=NOW - 60, completed=NOW))
            ws, mine = metrics.summarize_ws(jobs), metrics.summarize_mine(jobs, "L900000001", NOW, 1)
            user, cluster = metrics.user_rows(jobs, "", NOW)[0], metrics.cluster_rows(jobs, [], NOW)[0]
            for row in (ws, mine, user, cluster, cluster["by_quota"][quota]):
                self.assertEqual((row["running_jobs"], row["running_gpus"], row["queued_jobs"], row["queued_gpus"]),
                                 (3, 7, 3, 56))
            self.assertEqual((ws["recovering_jobs"], ws["starting_jobs"], ws["starting_gpus"]), (1, 1, 16))
            self.assertEqual((ws[first + "_running_gpus"], mine[first + "_running_gpus"]), (7, 7))
            mix, point = metrics.node_composition(jobs, "L900000001"), metrics.history_point(jobs, "L900000001", NOW)
            self.assertEqual((mix["running"]["gpus"], mix["queued"]["gpus"]), (7, 56))
            self.assertEqual((point["ws"]["rg"], point["mine"]["rg"], point["c"]["gpu-cluster-a"][
                {"spot": "spot_rg", "reserved": "res_rg"}[first]]), (7, 7, 7))
            self.assertEqual(point["mine"]["res_g"], 7 if quota == "RESERVED" else 0)

    def test_mine(self):
        m = metrics.summarize_mine(self.jobs, "L900000001", NOW, 1)
        self.assertEqual((m["running_jobs"], m["running_gpus"], m["queued_jobs"], m["queued_gpus"]), (2, 3, 1, 4))
        self.assertEqual((m["reserved_running_gpus"], m["reserved_quota_gpus"], m["spot_running_gpus"]), (1, 1, 2))
        # What was taken back is not among those that failed, here as everywhere else.
        self.assertEqual([m[k] for k in ("finished_24h", "failed_24h", "reclaimed_24h", "maybe_preempted_24h")],
                         [1, 0, 1, 1])
        # r1 2 GPUs x 2 h + r2 1 x 1 h + done 1 x 4.5 h + pre 1 x (70 min)
        self.assertAlmostEqual(m["gpu_hours_24h"], round(4 + 1 + 4.5 + 70 / 60.0, 2))
        empty = metrics.summarize_mine(self.jobs, "", NOW, 1)
        self.assertEqual(empty["running_jobs"], 0)

    def test_clusters(self):
        rows = metrics.cluster_rows(self.jobs, [{"cluster": "debug-mig-cluster-a", "cluster_display": "m",
                                                  "state": "RUNNING"}], NOW)
        self.assertEqual([r["name"] for r in rows],
                         ["gpu-cluster-a", "gpu-cluster-b", "debug-cluster-a", "debug-mig-cluster-a"])
        self.assertEqual([r["kind"] for r in rows], ["computing", "computing", "debug", "debug"])
        a = rows[0]
        self.assertEqual((a["running_jobs"], a["running_gpus"], a["queued_jobs"], a["queued_gpus"]), (3, 4, 2, 5))
        self.assertEqual(a["by_quota"]["SPOT"], {"running_jobs": 2, "running_gpus": 3, "queued_jobs": 2,
                                                 "queued_gpus": 5})
        self.assertEqual(a["by_quota"]["RESERVED"]["running_gpus"], 1)
        self.assertEqual(a["oldest_queue_min"], 30.0)
        self.assertEqual(a["started_1h"], 1)
        self.assertEqual(a["finished_1h"], 2)
        self.assertEqual(a["failed_spot_1h"], 1)
        self.assertEqual(a["short_spot_fail_1h"], 0)
        self.assertEqual(rows[3]["cci_running"], 1)
        self.assertEqual(rows[3]["running_jobs"], 0)

    def test_eta_needs_three_samples(self):
        base = [job("w%d" % i, "running", gpus=1, created=NOW - 2 * H, started=NOW - 2 * H + (i + 1) * 600)
                for i in range(2)]
        row = metrics.cluster_rows(base, [], NOW)[0]
        self.assertIsNone(row["eta_1gpu_spot_min"])
        self.assertEqual(row["wait_recent"], {"hours": 6, "n": 2, "p50": 15.0, "p80": 18.0, "p90": 19.0})
        base.append(job("w2", "succeeded", gpus=1, created=NOW - 3 * H, started=NOW - 3 * H + 1800,
                        completed=NOW - H))
        base.append(job("big", "running", gpus=8, created=NOW - 3 * H, started=NOW - 3 * H + 6000))
        row = metrics.cluster_rows(base, [], NOW)[0]
        self.assertEqual(row["eta_1gpu_spot_min"], 20.0)
        old = job("w9", "succeeded", gpus=1, created=NOW - 9 * H, started=NOW - 8 * H, completed=NOW - 7 * H)
        self.assertIsNone(metrics.cluster_rows(base[:2] + [old], [], NOW)[0]["eta_1gpu_spot_min"])

    def test_short_spot_failure(self):
        jobs = [job("f1", "failed", gpus=1, created=NOW - H, started=NOW - 40 * 60, completed=NOW - 30 * 60),
                job("f2", "failed", gpus=1, created=NOW - 2 * H, started=NOW - 90 * 60, completed=NOW - 10 * 60)]
        row = metrics.cluster_rows(jobs, [], NOW)[0]
        self.assertEqual((row["failed_spot_1h"], row["short_spot_fail_1h"]), (2, 1))

    def test_users(self):
        rows = metrics.user_rows(self.jobs, "L900000001", NOW)
        self.assertEqual([r["user"] for r in rows], ["L900000002", "L900000001", "L900000003"])
        me = rows[1]
        self.assertTrue(me["mine"])
        self.assertEqual((me["running_gpus"], me["queued_gpus"]), (3, 4))
        self.assertEqual((me["failed_24h"], me["reclaimed_24h"]), (0, 1))
        self.assertEqual(me["jobs_24h"], 5)
        only = metrics.user_rows(self.jobs, "L900000001", NOW, show_other_users=False)
        self.assertEqual([r["user"] for r in only], ["L900000001"])

    def test_no_run_ends_in_two_ways(self):
        """The large screen once told a lab that 154 of its runs had failed when it were 7."""
        ends = [job("a", "succeeded", completed=NOW - H), job("b", "stopped", completed=NOW - H),
                job("c", "failed", completed=NOW - H), job("d", "failed", completed=NOW - H, maybe_preempted=True),
                job("e", "failed", completed=NOW - 2 * H, maybe_preempted=True),
                job("old", "failed", completed=NOW - 25 * H, maybe_preempted=True),
                job("on", "running", started=NOW - H)]
        want = {"finished_24h": 1, "failed_24h": 1, "reclaimed_24h": 2}
        self.assertEqual(metrics.ends_24h(ends[:5]), want)
        head = {"id": "p", "name": "P", "slot": 0, "auto": False}
        for row in (metrics.summarize_mine(ends, "L900000001", NOW, 1), metrics.user_rows(ends, "L900000001", NOW)[0],
                    metrics.project_rows([dict(j, project="p") for j in ends], [head], NOW, {})[0]):
            self.assertEqual({k: row.get(k, want[k]) for k in want}, want)
            self.assertIn("reclaimed_24h", row)

    def test_recent_and_sort(self):
        recent = metrics.recent_finished(self.jobs, NOW, 24)
        self.assertEqual([j["name"] for j in recent], ["done", "pre"])
        active = metrics.sort_active([j for j in self.jobs if j["phase"] in metrics.ACTIVE_PHASES])
        self.assertTrue(all(j["mine"] for j in active[:3]))
        self.assertEqual(active[0]["phase"], "running")

    def test_cci_summary(self):
        apps = [{"state": "RUNNING", "gpus": 1, "ready": 1, "mine": True},
                {"state": "RUNNING", "gpus": 0, "ready": 1, "mine": False},
                {"state": "SUSPENDED", "gpus": 1, "ready": 0, "mine": True}]
        self.assertEqual(metrics.cci_summary(apps), {"apps": 3, "running": 2, "running_gpus": 1, "mine_running": 1})


class WordsTests(unittest.TestCase):
    def test_clusters_are_called_as_on_the_pages(self):
        for name, label in (("gpu-cluster-b", "集群 B"), ("gpu_cluster_b", "集群 B"), ("gpu-cluster-12", "集群 12"),
                            ("computing-cluster-07x", "07x"), ("computing-cluster-07x-02", "07x-02"),
                            ("debug-cluster-a", "调试 A"), ("debug-mig-cluster-07x", "调试 MIG 07x"), ("alpha", "alpha"),
                            ("debug-cluster", "调试"), ("computing-cluster", "computing-cluster"), ("", "未知"),
                            (None, "未知")):
            self.assertEqual(metrics.cluster_label(name), label, name)

    def test_a_space_where_chinese_meets_latin(self):
        for parts, text in ((("评测", "利用率偏低"), "评测利用率偏低"), (("Agent RL", "利用率偏低"), "Agent RL 利用率偏低"),
                            (("交到", "集群 B"), "交到集群 B"), (("集群 B", "现在要等"), "集群 B 现在要等"),
                            (("交到", "07x"), "交到 07x"), (("x1", "在", "调试 A", "等了 2 小时"), "x1 在调试 A 等了 2 小时"),
                            (("主要是", "rm-7（旧）", "的"), "主要是 rm-7（旧）的"), (("一", "", "二", ""), "一二"),
                            (("a", "b"), "ab"), ((), "")):
            self.assertEqual(metrics.joined(*parts), text)

    def test_the_sources_are_called_as_on_the_pages(self):
        path = os.path.join(os.path.dirname(metrics.__file__), "web", "js", "core", "status.js")
        with open(path, encoding="utf-8") as f:
            page = f.read()
        for name, label in metrics.SOURCE_NAMES.items():
            self.assertRegex(page, "%s: '%s'" % (name, label))


class ProjectRowsTests(unittest.TestCase):
    HEADS = [{"id": pid, "name": pid.upper(), "slot": slot, "auto": False}
             for pid, slot in (("agent", 0), ("rm", 1), ("eval", 2), ("other", None))]

    def rows(self, jobs, cards=None, pool=False):
        return {r["id"]: r for r in metrics.project_rows(jobs, self.HEADS, NOW, cards or {}, pool)}

    @staticmethod
    def of(project, *args, **kw):
        serving = kw.pop("serving", None)
        return dict(job(*args, **kw), project=project, serving=serving)

    def test_counts(self):
        jobs = [self.of("agent", "a", "running", gpus=4, created=NOW - 3 * H, started=NOW - 2 * H),
                self.of("agent", "b", "queued", gpus=2, created=NOW - H),
                self.of("agent", "c", "succeeded", created=NOW - 9 * H, started=NOW - 8 * H, completed=NOW - 5 * H),
                self.of("agent", "d", "failed", created=NOW - 9 * H, started=NOW - 8 * H, completed=NOW - 7 * H,
                        maybe_preempted=True),
                self.of("agent", "e", "failed", created=NOW - 9 * H, completed=NOW - 7 * H),
                self.of("agent", "f", "failed", gpus=8, created=NOW - 60 * H, started=NOW - 50 * H, completed=NOW - 30 * H),
                self.of("rm", "g", "succeeded", gpus=2, created=NOW - 26 * H, started=NOW - 25 * H, completed=NOW - 23 * H),
                self.of(None, "x", "running", user="L900000002", gpus=8, created=NOW - H, started=NOW - H)]
        rows = self.rows(jobs, {"agent": {"gpus": 3, "avg_util": 71.5, "avg_mem_pct": 40, "low_gpus": 2, "idle_gpus": 1}})
        self.assertEqual(rows["agent"], {
            "id": "agent", "name": "AGENT", "slot": 0, "auto": False, "running_jobs": 1, "running_gpus": 4,
            "queued_jobs": 1, "queued_gpus": 2, "gpu_hours_24h": 12.0, "finished_24h": 1, "failed_24h": 1,
            "reclaimed_24h": 1, "sampled_gpus": 3, "util": 71.5, "mem_pct": 40, "low_gpus": 2, "idle_gpus": 1,
            "serving_gpus": None})
        self.assertEqual((list(rows), rows["rm"]["gpu_hours_24h"], rows["rm"]["util"]), (["agent", "rm"], 2.0, None))
        self.assertEqual(self.rows([]), {})

    def test_cards_that_work_for_another_project(self):
        jobs = [self.of("agent", "a", "running", gpus=4, created=NOW - H, started=NOW - H),
                self.of("agent", "b", "running", gpus=2, created=NOW - H, started=NOW - H, serving="rm"),
                self.of("agent", "c", "queued", gpus=8, created=NOW - H, serving="rm")]
        rows = self.rows(jobs, pool=True)
        self.assertEqual({pid: (r["running_gpus"], r["serving_gpus"]) for pid, r in rows.items()},
                         {"agent": (6, 4), "rm": (0, 2)})


class HistoryTests(unittest.TestCase):
    def test_history_point(self):
        jobs = [job("r", "running", gpus=2, quota="RESERVED", created=NOW - H, started=NOW - 600),
                job("q", "queued", cluster="gpu-cluster-b", gpus=4, user="x", created=NOW - 600)]
        p = metrics.history_point(jobs, "L900000001", NOW, 123)
        self.assertEqual(p["ws"], {"rj": 1, "rg": 2, "qj": 1, "qg": 4})
        self.assertEqual(p["mine"], {"rj": 1, "rg": 2, "qj": 0, "qg": 0, "res_g": 2})
        self.assertEqual(p["c"]["gpu-cluster-b"]["spot_qg"], 4)
        self.assertEqual(p["c"]["gpu-cluster-a"]["res_rg"], 2)
        self.assertEqual(p["afs_used"], 123)

    def test_waits_report(self):
        jobs = [job("a", "running", gpus=1, created=NOW - 3 * H, started=NOW - 3 * H + 600),
                job("b", "succeeded", gpus=4, quota="RESERVED", created=NOW - 2 * H, started=NOW - 2 * H + 60,
                    completed=NOW - H),
                job("c", "running", cluster="gpu-cluster-b", gpus=1, created=NOW - 50 * H, started=NOW - 48 * H)]
        rep = metrics.waits_report(jobs, NOW, 24)
        self.assertEqual(rep["hours"], 24)
        self.assertEqual(list(rep["clusters"]), ["gpu-cluster-a"])
        c = rep["clusters"]["gpu-cluster-a"]
        self.assertEqual((c["ALL"]["n"], c["SPOT"]["n"], c["RESERVED"]["n"]), (2, 1, 1))
        self.assertEqual(c["SPOT"]["p50"], 10.0)
        self.assertEqual(len(rep["trend"]), 2)
        self.assertEqual(rep["trend"][0]["c"]["gpu-cluster-a"], {"p50": 10.0, "n": 1})
        self.assertEqual(rep["trend"][0]["t"] % 3600, 0)


class AfsTests(unittest.TestCase):
    def test_growth(self):
        tb = 1024 ** 4
        samples = [(NOW + i * H, int(1.0 * tb + i * 0.01 * tb)) for i in range(13)]
        g = metrics.growth_per_day(samples)
        self.assertAlmostEqual(g / tb, 0.24, places=3)
        self.assertIsNone(metrics.growth_per_day(samples[:3]))
        self.assertIsNone(metrics.growth_per_day([]))

    def test_block(self):
        tb = 1024 ** 4
        row = {"dir": "/L900000001", "used_bytes": int(1.6 * tb), "quota_bytes": int(2.2 * tb),
               "used_text": "1.6 TB", "quota_text": "2.2 TB", "used_files": 10, "files_quota": None,
               "state": "setting"}
        samples = [(NOW + i * H, int((1.0 + i * 0.05) * tb)) for i in range(13)]
        b = metrics.afs_block(row, "vol", "/L900000001", samples)
        self.assertEqual(b["used_pct"], 72.727)     # whoever prints it rounds it
        self.assertEqual((b["volume_id"], round(b["step_bytes"] / tb, 6)), ("vol", .1))
        self.assertAlmostEqual(b["days_to_full"], 0.5, places=1)
        self.assertIsNone(metrics.afs_block(None, "vol", "/x", []))
        # Without a quota or a reading there is nothing to work out.
        for change in ({"quota_bytes": None}, {"used_bytes": None, "used_text": None}):
            b = metrics.afs_block(dict(row, **change), "vol", "/x", samples)
            self.assertEqual((b["used_pct"], b["days_to_full"]), (None, None))
        self.assertIsNone(metrics.afs_block(row, "vol", "/x", samples[:2])["days_to_full"])

    def full_in(self, used, samples, quota=2.2):
        tb = 1024 ** 4
        row = {"used_bytes": int(used * tb), "quota_bytes": int(quota * tb), "used_text": "%.1f TB" % used}
        return metrics.afs_block(row, "vol", "/x", [(t, x * tb) for t, x in samples])["days_to_full"]

    def test_the_day_does_not_jump_with_the_readings(self):
        """The platform gives the usage in steps of 0.1 TB, which it takes days to fill."""
        def read(hour):
            return round(1.62 + hour * .03 / 24, 1)          # 0.03 TB a day
        days = {}
        for hour in range(168, 21 * 24):
            seen = [(NOW + h * H, read(h)) for h in range(hour - 168, hour + 1)]
            days[hour] = self.full_in(read(hour), seen, quota=2.6) + hour / 24.0
        moves = [abs(days[h] - days[h - 1]) for h in range(169, 21 * 24)]
        self.assertLess(max(moves), 2.2)                      # a step is worth 3.3 days, and more on a slow week
        self.assertLess(max(abs(d - (2.6 - 1.62) / .03) for d in days.values()), 9)

    def test_the_line_is_not_believed_more_than_the_reading(self):
        grown = [(NOW + h * H, 1.5 + h * .1 / 24) for h in range(73)]          # 1.8 TB in the end
        self.assertEqual(self.full_in(1.8, grown), 4.0)
        # Half a terabyte more or less than the line says: it is what the platform says now.
        self.assertEqual((self.full_in(2.1, grown), self.full_in(1.3, grown)), (1.5, 8.5))
        self.assertEqual((self.full_in(2.2, grown), self.full_in(2.3, grown)), (0.0, 0.0))

    def course(self, level, days=7, every=600, quota=2.0, without=(0, 0)):
        """The block for a usage that was ``level(days ago)`` TB, told in steps of 0.1 TB; ``without``: the days ago
        between which nobody read it."""
        tb, samples = 1024 ** 4, []
        for i in range(int(days * 86400 / every), -1, -1):
            ago = i * every / 86400.0
            if not without[0] > ago > without[1]:
                samples.append((NOW - i * every, round(level(ago), 1) * tb))
        used = round(level(0), 1)
        row = {"used_bytes": int(used * tb), "quota_bytes": int(quota * tb), "used_text": "%.1f TB" % used}
        return metrics.afs_block(row, "vol", "/x", samples)

    def pace(self, block):
        """TB a day, the days since when that holds, and what changed at once, in TB."""
        tb, since, jump = 1024.0 ** 4, block["growth_since"], block["jump_bytes"]
        return (None if block["growth_bytes_per_day"] is None else round(block["growth_bytes_per_day"] / tb, 2),
                None if since is None else round((NOW - since) / 86400.0, 1), None if jump is None else round(jump / tb, 1))

    def test_between_which_days_it_is_full(self):
        """One step of the platform is worth days, so the day is told with the first and the last one."""
        b = self.course(lambda ago: 1.62 - .04 * ago)              # "1.6 TB", and 0.38 TB to go
        self.assertEqual(self.pace(b), (.04, None, None))
        first, last = ((b[k] - NOW) / 86400.0 for k in ("full_from", "full_to"))
        self.assertTrue(first < 9.5 < last, (first, last))
        # Seven days with three steps in them bring at least two and at most four, and what is left is .35 to .45 TB.
        self.assertAlmostEqual(first, .35 / (.4 / 7), delta=.1)
        self.assertAlmostEqual(last, .45 / (.2 / 7), delta=.1)
        self.assertTrue(first <= b["days_to_full"] <= last)
        # The day goes by the level, and a page that has only that and the pace finds the same day.
        tb = 1024.0 ** 4
        self.assertAlmostEqual((2 * tb - b["level_bytes"]) / b["growth_bytes_per_day"], b["days_to_full"], delta=.06)
        # Less than half a step is left: it can be full at any moment.
        b = self.course(lambda ago: 1.62 - .04 * ago, quota=1.64)
        self.assertEqual(b["full_from"], NOW)
        # Nothing to tell: it does not grow, it is full, or nobody knows yet.
        for level, days in ((lambda ago: 1.5 + .04 * ago, 7), (lambda ago: 2.0, 7), (lambda ago: 1.5 - .9 * ago, .2)):
            b = self.course(level, days)
            self.assertEqual((b["full_from"], b["full_to"]), (None, None))
        exact = metrics.afs_block({"used_bytes": 5, "quota_bytes": 9}, "vol", "/x", [(NOW + i * H, i) for i in range(9)])
        self.assertEqual(exact["full_from"], exact["full_to"])     # a reading without a text has no step

    def test_the_line_begins_after_a_deletion(self):
        """Somebody deletes a terabyte or copies one: that says nothing about how the usage grows."""
        def grows(ago):
            return 1.1 - .04 * ago
        at_once = self.course(lambda ago: grows(ago) + (1 if ago > 3 else 0))
        self.assertEqual(self.pace(at_once)[1:], (3.0, -1.0))
        self.assertAlmostEqual(self.pace(at_once)[0], .04, delta=.011)    # there is only one step in three days
        self.assertAlmostEqual(at_once["days_to_full"], .9 / .04, delta=6)
        # It takes hours to delete so much.
        slowly = self.course(lambda ago: grows(ago) + min(1, max(0, (ago - 3) * 24 / 8)))
        self.assertEqual((self.pace(slowly)[2], self.pace(slowly)[0] < .06), (-1.0, True))
        self.assertAlmostEqual(self.pace(slowly)[1], 3, delta=.2)
        copied = self.course(lambda ago: grows(ago) - (.6 if ago > 2 else 0))
        self.assertEqual(self.pace(copied)[1:], (2.0, .6))
        # The last one counts.
        twice = self.course(lambda ago: grows(ago) - (.8 if ago > 5 else 0) + (.7 if ago > 2.5 else 0))
        self.assertEqual(self.pace(twice)[1:], (2.5, -.7))

    def test_less_than_a_day_after_a_deletion(self):
        b = self.course(lambda ago: 1.1 - .04 * ago + (1 if ago > .9 else 0))
        self.assertEqual((self.pace(b), b["days_to_full"], b["full_from"], b["level_bytes"]),
                         ((None, .9, -1.0), None, None, None))
        self.assertIsNotNone(self.course(lambda ago: 1.1 - .2 * ago + (1 if ago > 1.1 else 0))["growth_bytes_per_day"])
        # One step in that time does not tell how fast it grows.
        self.assertIsNone(self.course(lambda ago: 1.1 - .04 * ago + (1 if ago > 1.1 else 0))["growth_bytes_per_day"])

    def test_one_step_in_the_first_hours_is_no_pace(self):
        """A new panel saw the usage go from 1.4 to 1.5 TB in its first hours: half a terabyte a day, and AFS full
        tomorrow, where it is 0.04 TB a day and two weeks."""
        for hours in (6, 7, 12, 24, 48):
            for ago in (.1, .5, .9):  # when in that time the step lies
                b = self.course(lambda d: 1.45 - .04 * (d - ago * hours / 24.0) + 1e-6, days=hours / 24.0)
                self.assertEqual([b[k] for k in ("growth_bytes_per_day", "days_to_full", "full_from", "full_to")],
                                 [None] * 4, (hours, ago))
        # Two steps do tell it, and from the third day on a single one does no harm.
        fast = self.course(lambda ago: 1.62 - .9 * ago, days=.3)
        self.assertAlmostEqual(fast["days_to_full"], .38 / .9, delta=.2)
        self.assertTrue(fast["full_from"] <= NOW + .38 / .9 * 86400 <= fast["full_to"])
        slow = self.course(lambda ago: 1.5 - .02 * ago, days=4)
        self.assertGreater(slow["days_to_full"], 7)
        self.assertLess(slow["full_to"], NOW + 400 * 86400)

    def test_the_true_day_lies_between_the_two(self):
        for pace in (.03, .06, .12):
            for start in range(10):
                for days in (2, 3.5, 7):
                    used = 1.4 + start * .013
                    b = self.course(lambda ago: used - pace * ago, days=days)
                    if b["full_from"] is not None:
                        self.assertTrue(b["full_from"] <= NOW + (2 - used) / pace * 86400 <= b["full_to"], (pace, used, days))
                        self.assertTrue(b["full_from"] <= NOW + (b["days_to_full"] + .06) * 86400, (pace, used, days))

    def test_a_deletion_may_take_a_day(self):
        """0.6 TB went on day 4, in half an hour or in a day: the usage does not shrink because of that."""
        def grows(ago, hours, began=3):
            return 1.91 - .08 * ago - .6 * min(1, max(0, (began - ago) * 24 / hours))
        for hours in (.5, 3, 6, 12, 24):
            b = self.course(lambda ago: grows(ago, hours))
            self.assertEqual((b["jump_bytes"] or 0) < -.4 * 1024 ** 4, True, hours)
            self.assertAlmostEqual((NOW - b["growth_since"]) / 86400, 3 - hours / 24, delta=.35, msg=hours)
            if hours < 24:  # three days or two steps after it there is a date again
                self.assertAlmostEqual(b["days_to_full"], .69 / .08, delta=2.6, msg=hours)
        # It fell into a pause of the panel, in which the usual growth would have made up for a part of it.
        b = self.course(lambda ago: grows(ago, 1, 4), without=(5, 3))
        self.assertEqual(self.pace(b)[1:], (3.0, -.4))
        self.assertAlmostEqual(b["days_to_full"], .69 / .08, delta=2.6)

    def test_what_is_no_sudden_change(self):
        for level in (lambda ago: 1.5 - .3 * (ago > 3), lambda ago: 1.95 - .25 * ago):  # three steps; a busy week
            self.assertEqual(self.pace(self.course(level))[1:], (None, None))
        # The panel was closed for days while it went on growing.
        self.assertEqual(self.pace(self.course(lambda ago: 1.8 - .16 * ago, without=(4, 1.5))), (.16, None, None))
        # In that time a terabyte was deleted.
        b = self.course(lambda ago: 1.1 - .04 * ago + (1 if ago > 2 else 0), without=(2.4, 1.6))
        self.assertEqual(self.pace(b)[1:], (1.6, -1.0))
        # Below a terabyte the platform is exact to 0.1 GB: a few of these steps are nothing.
        gb = 1024 ** 3
        samples = [(NOW - i * 600, int((512 - i * .4 / 144 - (i > 200)) * 10) * gb // 10) for i in range(1000, -1, -1)]
        row = {"used_bytes": samples[-1][1], "quota_bytes": 2048 * gb, "used_text": "%.1f GB" % (samples[-1][1] / gb)}
        self.assertIsNone(metrics.afs_block(row, "vol", "/x", samples)["growth_since"])

    def test_the_step_of_a_reading(self):
        tb = 1024.0 ** 4
        for used, text, step in ((2.1, "2.1 TB", .1), (2, "2 TB", .1), (2.13, "2.13TB", .01), (0, "0 B", 0), (5, None, 0)):
            self.assertAlmostEqual(metrics._reading_step(used * tb, text) / tb, step, msg=text)



class NodeCompositionTests(unittest.TestCase):
    def mixjob(self, name, per, n, phase="running", quota="SPOT", cluster="gpu-cluster-a", user="L900000001",
               uid=None, spec="8XN6lS-80GB"):
        j = job(name, phase, cluster=cluster, quota=quota, gpus=per * n, user=user)
        j.update(uid=uid or name, nodes=n, node_gpus=[[per, n]], spec_desc=spec)
        return j

    def by(self, mix):
        return {r["gpus"]: (r["nodes"], r["gpu_total"], r["jobs"]) for r in mix["by_gpus"]}

    def test_running_nodes_grouped_by_gpus_per_worker(self):
        jobs = [self.mixjob("pt-a", 1, 1), self.mixjob("pt-b", 1, 1), self.mixjob("pt-c", 2, 1),
                self.mixjob("pt-d", 4, 1, quota="RESERVED"), self.mixjob("pt-e", 8, 2, cluster="gpu-cluster-b"),
                self.mixjob("pt-f", 3, 1), self.mixjob("pt-g", 0, 1, spec="1Xn6lv-3g-40g-40GB"),
                self.mixjob("pt-other", 8, 4, user="L900000002"),
                self.mixjob("pt-q1", 8, 1, phase="queued"), self.mixjob("pt-q2", 1, 1, phase="queued"),
                self.mixjob("pt-s", 2, 1, phase="starting")]
        mix = metrics.node_composition(jobs, "L900000001", {"pt-e:pt-e": "H100 80GB HBM3"})
        self.assertTrue(mix["me"])
        run = mix["running"]
        self.assertEqual(self.by(run), {0: (1, 0, 1), 1: (2, 2, 2), 2: (1, 2, 1), 3: (1, 3, 1), 4: (1, 4, 1),
                                        8: (2, 16, 1)})
        self.assertEqual((run["nodes"], run["gpus"], run["jobs"]), (8, 27, 7))
        self.assertEqual(run["other"], {"nodes": 2, "gpus": 3})
        self.assertEqual([r["standard"] for r in run["by_gpus"]], [False, True, True, False, True, True])
        self.assertEqual(run["by_quota"]["RESERVED"]["nodes"], 1)
        self.assertEqual(run["by_quota"]["SPOT"]["gpus"], 23)
        clusters = {c["name"]: c for c in run["by_cluster"]}
        self.assertEqual(clusters["gpu-cluster-b"]["nodes"], 2)
        self.assertEqual(clusters["gpu-cluster-b"]["by_quota"]["SPOT"]["gpus"], 16)
        self.assertEqual(clusters["gpu-cluster-a"]["gpus"], 11)
        models = {(m["name"], m["source"]): m["gpus"] for m in run["models"]}
        self.assertEqual(models[("H100 80GB HBM3", "nvidia-smi")], 16)
        self.assertEqual(models[("8XN6lS-80GB", "spec")], 11)
        eight = next(r for r in run["by_gpus"] if r["gpus"] == 8)
        self.assertEqual(eight["models"], [{"name": "H100 80GB HBM3", "nodes": 2}])
        q = mix["queued"]
        self.assertEqual(self.by(q)[8], (1, 8, 1))
        self.assertEqual(self.by(q)[1], (1, 1, 1))
        self.assertEqual((q["nodes"], q["gpus"]), (3, 11))  # one of them is starting
        self.assertEqual(q["by_quota"]["SPOT"]["nodes"], 3)

    def test_standard_sizes_are_always_listed(self):
        mix = metrics.node_composition([], "L900000001")
        self.assertEqual([r["gpus"] for r in mix["running"]["by_gpus"]], [1, 2, 4, 8])
        self.assertEqual(mix["running"]["nodes"], 0)
        none = metrics.node_composition([self.mixjob("pt-a", 1, 1)], "")
        self.assertFalse(none["me"])
        self.assertEqual(none["running"]["nodes"], 0)

    def test_records_without_per_worker_counts(self):
        j = job("pt-old", "running", gpus=16)
        j.update(nodes=2, spec_desc="8XN6lS-80GB")
        mix = metrics.node_composition([j], "L900000001")
        self.assertEqual(self.by(mix["running"])[8], (2, 16, 1))


if __name__ == "__main__":
    unittest.main()
