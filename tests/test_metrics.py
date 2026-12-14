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
        self.assertEqual(block["by_gpus"]["1"], {"n": 2, "p50": 15.0, "p90": 19.0})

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
        self.assertEqual((ws["running_jobs"], ws["running_gpus"]), (3, 11))
        self.assertEqual((ws["queued_jobs"], ws["queued_gpus"]), (3, 6))
        self.assertEqual((ws["starting_jobs"], ws["starting_gpus"]), (1, 1))
        self.assertEqual(ws["recovering_jobs"], 1)
        self.assertEqual(ws["active_users"], 3)
        self.assertEqual((ws["spot_running_gpus"], ws["reserved_running_gpus"]), (10, 1))
        self.assertEqual((ws["spot_queued_gpus"], ws["reserved_queued_gpus"]), (5, 1))

    def test_mine(self):
        m = metrics.summarize_mine(self.jobs, "L900000001", NOW, 1)
        self.assertEqual((m["running_jobs"], m["running_gpus"], m["queued_jobs"], m["queued_gpus"]), (2, 3, 1, 4))
        self.assertEqual((m["reserved_running_gpus"], m["reserved_quota_gpus"], m["spot_running_gpus"]), (1, 1, 2))
        self.assertEqual((m["finished_24h"], m["failed_24h"], m["maybe_preempted_24h"]), (1, 1, 1))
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
        self.assertEqual((a["running_jobs"], a["running_gpus"], a["queued_jobs"], a["queued_gpus"]), (2, 3, 1, 4))
        self.assertEqual(a["by_quota"]["SPOT"], {"running_jobs": 1, "running_gpus": 2, "queued_jobs": 1,
                                                 "queued_gpus": 4})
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
        self.assertEqual(row["wait_recent"], {"hours": 6, "n": 2, "p50": 15.0, "p90": 19.0})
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
        self.assertEqual((me["running_gpus"], me["queued_gpus"], me["failed_24h"]), (3, 4, 1))
        self.assertEqual(me["jobs_24h"], 5)
        only = metrics.user_rows(self.jobs, "L900000001", NOW, show_other_users=False)
        self.assertEqual([r["user"] for r in only], ["L900000001"])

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

    def test_downsample(self):
        pts = [{"t": NOW + i, "ws": {"rg": i % 2}, "mine": {"rg": 1},
                "c": ({"a": {"rg": 2}} if i % 2 else {}), "afs_used": None if i % 3 else 300}
               for i in range(2000)]
        out = metrics.downsample(pts, 600)
        self.assertLessEqual(len(out), 600)
        self.assertGreater(len(out), 500)
        self.assertEqual(out, sorted(out, key=lambda p: p["t"]))
        for p in out:
            self.assertGreaterEqual(p["ws"]["rg"], 0)
            self.assertLessEqual(p["ws"]["rg"], 1)
            self.assertEqual(p["mine"]["rg"], 1)
            self.assertLessEqual(p["c"]["a"]["rg"], 2)
        self.assertEqual(out[0]["afs_used"], 300)
        small = pts[:10]
        self.assertEqual(metrics.downsample(small, 600), small)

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
        g = metrics.afs_growth(samples)
        self.assertAlmostEqual(g / tb, 0.24, places=3)
        self.assertIsNone(metrics.afs_growth(samples[:3]))
        self.assertIsNone(metrics.afs_growth([]))

    def test_block(self):
        tb = 1024 ** 4
        row = {"dir": "/L900000001", "used_bytes": int(1.6 * tb), "quota_bytes": int(2.2 * tb),
               "used_text": "1.6 TB", "quota_text": "2.2 TB", "used_files": 10, "files_quota": None,
               "state": "setting"}
        samples = [(NOW + i * H, int((1.0 + i * 0.05) * tb)) for i in range(13)]
        b = metrics.afs_block(row, "vol", "/L900000001", samples)
        self.assertEqual(b["used_pct"], 72.7)
        self.assertEqual(b["volume_id"], "vol")
        self.assertAlmostEqual(b["days_to_full"], 0.5, places=1)
        self.assertIsNone(metrics.afs_block(None, "vol", "/x", []))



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
        self.assertEqual((q["nodes"], q["gpus"]), (2, 9))
        self.assertEqual(q["by_quota"]["SPOT"]["nodes"], 2)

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
