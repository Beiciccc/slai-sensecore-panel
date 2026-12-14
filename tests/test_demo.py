import json
import os
import tempfile
import unittest
from unittest import mock

from _util import NOW

from scpanel import demo, metrics, model
from scpanel import sco as sco_mod
from scpanel.gpu import parse_smi
from scpanel.collector import Collector, doctor_checks
from scpanel.config import ConfigStore
from scpanel.demo import FakeSco
from scpanel.model import normalize_job
from scpanel.sco import ACTIVE_STATES, Sco, ScoError, marked_section
from scpanel.store import Store


class FakeScoTests(unittest.TestCase):
    def setUp(self):
        self.sco = FakeSco(clock=lambda: NOW)

    def test_only_low_level_exec_is_replaced(self):
        self.assertTrue(issubclass(FakeSco, Sco))
        overridden = {k for k, v in vars(FakeSco).items() if callable(v) and k in vars(Sco)}
        self.assertEqual(overridden, {"__init__", "_exec", "_exec_tty"})
        for name in ("run", "list_jobs", "describe_job", "get_workers", "list_cci_apps", "afs_dir_quota",
                     "gpu_query"):
            self.assertIs(getattr(FakeSco, name), getattr(Sco, name))

    def test_allowlist_still_applies(self):
        with self.assertRaises(ScoError) as ctx:
            self.sco.run(["acp", "jobs", "delete", "pt-x"])
        self.assertEqual(ctx.exception.kind, "forbidden_command")
        self.assertEqual(self.sco.calls, [])

    def test_active_list(self):
        raw = self.sco.list_active_jobs("demo-ws")
        self.assertGreater(len(raw), 10)
        self.assertTrue(all(r["state"] in ACTIVE_STATES for r in raw))
        self.assertTrue(all("startup_script" in r["roles"][0] for r in raw))  # same shape as the real thing
        jobs = [normalize_job(r, demo.DEMO_ME, NOW) for r in raw]
        self.assertEqual({j["cluster"] for j in jobs} - {c[0] for c in demo.CLUSTERS}, set())
        self.assertTrue(any(j["phase"] == "queued" for j in jobs))
        self.assertTrue(any(j["phase"] == "running" for j in jobs))

    def test_too_large_pages_are_halved(self):
        raw = self.sco.list_jobs("demo-ws", page_size=500, created_after=NOW - 72 * 3600, max_pages=2)
        sizes = [a for c in self.sco.calls for a in c if a.startswith("--page-size=")]
        self.assertEqual(sizes[:2], ["--page-size=500", "--page-size=250"])
        self.assertEqual(len(raw), len({r["name"] for r in raw}))

    def test_created_after_and_empty(self):
        self.assertEqual(self.sco.list_jobs("demo-ws", created_after=NOW + 3600), [])
        recent = self.sco.list_jobs("demo-ws", created_after=NOW - 3600)
        self.assertTrue(all(normalize_job(r)["created"] >= NOW - 3600 for r in recent))

    def test_describe_workers_cci_afs(self):
        raw = self.sco.list_active_jobs("demo-ws")
        running = next(r for r in raw if r["state"] == "RUNNING")
        desc = self.sco.describe_job("demo-ws", running["name"])
        self.assertEqual(desc["name"], running["name"])
        self.assertIn("AdditionalProperties", desc)
        workers = self.sco.get_workers("demo-ws", running["name"])
        self.assertGreaterEqual(len(workers), 1)
        self.assertEqual(workers[0]["phase"], "Running")
        self.assertIn("vCPU", workers[0]["resource"])
        with self.assertRaises(ScoError) as ctx:
            self.sco.describe_job("demo-ws", "pt-doesnotexist")
        self.assertEqual(ctx.exception.kind, "not_found")
        apps = self.sco.list_cci_apps("demo-ws", demo.DEMO_ME)
        self.assertGreater(len(apps), 5)
        self.assertTrue(all(a["name"].startswith("app-") and a["cluster"] for a in apps))
        self.assertTrue(all(a["created"] for a in apps))
        # Printed in local time with an offset, read back as UTC.
        self.assertIn("+0800CST", "".join(self.sco.run(["cci", "apps", "list", "-w", "demo-ws"]).split()))
        self.assertTrue(all(NOW - 5 * 86400 < a["created"] <= NOW for a in apps))
        long_names = [a for a in apps if len(a["display_name"]) > 28]
        for a in long_names:
            self.assertTrue(a["display_name"].startswith("notebook-"))
        rows = self.sco.afs_dir_quota(demo.DEMO_VOLUME, "/" + demo.DEMO_ME)
        self.assertEqual(rows[0]["dir"], "/" + demo.DEMO_ME)
        self.assertTrue(rows[0]["used_text"].endswith("TB"))
        with self.assertRaises(ScoError):
            self.sco.afs_dir_quota("22222222-2222-4222-8222-222222222222", "/x")
        self.assertEqual(self.sco.version(), "2.0.5-demo")

    def test_deterministic_and_continuous(self):
        a = FakeSco(clock=lambda: NOW).list_active_jobs("demo-ws")
        b = FakeSco(clock=lambda: NOW).list_active_jobs("demo-ws")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        later = FakeSco(clock=lambda: NOW + 60).list_active_jobs("demo-ws")
        common = {r["name"] for r in a} & {r["name"] for r in later}
        self.assertGreater(len(common), 0.8 * len(a))

    def test_render_box_roundtrip(self):
        text = demo.render_box(["A\n(B)", "C"], [["x" * 25 + "\n(name)", "v"]], [10, 4])
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("+") and lines[-1].startswith("+"))
        self.assertEqual(len(lines), 2 + 2 + 4 + 1)


class DemoGpuTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(sco_mod, "tty_supported", lambda: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sco = FakeSco(clock=lambda: NOW)

    def my_running(self):
        raw = self.sco.list_active_jobs("demo-ws")
        return [j for j in (normalize_job(r, demo.DEMO_ME, NOW) for r in raw) if j["mine"] and j["phase"] == "running"]

    def test_query_answers_look_like_nvidia_smi(self):
        jobs = [j for j in self.my_running() if j["gpus"]]
        self.assertTrue(jobs)
        seen = 0
        for j in jobs[:8]:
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

    def test_cpu_only_and_unknown_workers(self):
        job = demo.DemoJob()
        job.uid, job.spec, job.replicas = "0" * 32, demo.DEBUG_CPU, 1
        with self.assertRaises(ScoError) as ctx:
            parse_smi(marked_section(self.sco.world.smi_output(job, "pt-%s-worker-0" % job.uid, NOW)))
        self.assertEqual(ctx.exception.kind, "no_nvidia_smi")
        j = self.my_running()[0]
        with self.assertRaises(ScoError) as ctx:
            self.sco.gpu_query("demo-ws", j["name"], "pt-%s-worker-9" % ("f" * 32))
        self.assertEqual(ctx.exception.kind, "not_found")

    def test_node_mix_has_more_than_single_gpu_nodes(self):
        jobs = [normalize_job(r, demo.DEMO_ME, NOW) for r in self.sco.list_active_jobs("demo-ws")]
        mix = metrics.node_composition(jobs, demo.DEMO_ME)
        sizes = {r["gpus"] for r in mix["running"]["by_gpus"] if r["nodes"]}
        self.assertTrue(sizes & {2, 4, 8}, sizes)
        self.assertIn(1, sizes)
        self.assertGreater(mix["queued"]["nodes"] + mix["running"]["nodes"], 3)


class DemoCollectorTests(unittest.TestCase):
    def test_full_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
            store = Store(os.path.join(d, "panel.db"))
            col = Collector(cfg, store, FakeSco(clock=lambda: NOW), demo=True, clock=lambda: NOW)
            try:
                snap = col.run_cycle(backfill="sync")
                self.assertTrue(snap["demo"])
                self.assertEqual(len(snap["clusters"]), 4)
                self.assertGreater(snap["summary"]["ws"]["running_jobs"], 5)
                self.assertGreater(len(snap["recent"]), 20)
                self.assertGreaterEqual(len(snap["users"]), 3)
                self.assertIsNotNone(snap["afs"])
                self.assertEqual(cfg.get()["afs_volume_id"], demo.DEMO_VOLUME)
                blob = json.dumps(snap)
                self.assertNotIn("startup_script", blob)
                self.assertNotIn("base64", blob)
                checks = doctor_checks(cfg.get(), FakeSco(clock=lambda: NOW), d)
                # GPU sampling is the one check that may only warn (no pseudo-terminal on Windows).
                self.assertTrue(all(c["ok"] or (c.get("warn") and c["name"] == "显卡采样") for c in checks), checks)
                self.assertIn("node_mix", snap)
                self.assertIn("gpu", snap)
            finally:
                col.stop()
                store.close()


if __name__ == "__main__":
    unittest.main()
