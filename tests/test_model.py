import json
import unittest

from _util import NOW, fixture_json

from scpanel import model
from scpanel.model import find_afs_volume, normalize_job, parse_time, phase_of

ME = "L900000001"
WHITELIST = {"name", "uid", "display_name", "user", "mine", "cluster", "cluster_display", "quota", "priority",
             "spec", "spec_desc", "gpus", "mig", "cpu", "mem_gib", "nodes", "ready", "node_gpus", "state", "phase",
             "created", "started", "completed", "suspended", "updated", "image", "wait_s", "run_s",
             "maybe_preempted"}


def by_name(jobs):
    return {j["name"]: j for j in jobs}


class NormalizeTests(unittest.TestCase):
    def setUp(self):
        self.raw = fixture_json("jobs_list.json")
        self.jobs = by_name(normalize_job(r, ME, NOW) for r in self.raw)

    def test_whitelist_only(self):
        for j in self.jobs.values():
            self.assertEqual(set(j), WHITELIST)
            self.assertEqual(tuple(j), model.JOB_FIELDS)

    def test_no_private_fields_leak(self):
        blobs = [json.dumps(list(self.jobs.values()), ensure_ascii=False),
                 json.dumps(normalize_job(fixture_json("job_describe.json"), ME, NOW), ensure_ascii=False)]
        for blob in blobs:
            for needle in ("startup_script", "env", "mount", "base64", "/tmp/job.sh", "SC_PREFER_SHORT",
                           "PV_AFS", "11111111-2222"):
                self.assertNotIn(needle, blob)

    def test_phases(self):
        phases = {}
        for j in self.jobs.values():
            phases.setdefault(j["phase"], 0)
            phases[j["phase"]] += 1
        self.assertEqual(phases, {"queued": 5, "running": 4, "failed": 5, "succeeded": 5, "stopped": 4})

    def test_running_job_fields(self):
        j = self.jobs["pt-dpiirgfm"]
        self.assertEqual(j["state"], "RUNNING")
        self.assertEqual(j["user"], ME)
        self.assertTrue(j["mine"])
        self.assertEqual(j["cluster"], "gpu-cluster-b")
        self.assertEqual(j["cluster_display"], "gpu_cluster_b")
        self.assertEqual(j["quota"], "SPOT")
        self.assertEqual(j["priority"], "NORMAL")
        self.assertEqual(j["spec"], "N6lS.Iu.I10.1")
        self.assertEqual(j["spec_desc"], "1XN6lS-80GB")
        self.assertEqual((j["gpus"], j["mig"], j["nodes"], j["ready"]), (1, 0, 1, 1))
        self.assertEqual((j["cpu"], j["mem_gib"]), (22.0, 230.0))
        self.assertEqual(j["image"], "ngc-pytorch:25.06-cu12.9-py3.12-ubuntu24.04")
        self.assertEqual(j["wait_s"], 884.0)  # 19:45:20 - 19:30:36
        self.assertEqual(j["run_s"], NOW - j["started"])
        self.assertFalse(j["maybe_preempted"])

    def test_queued_job(self):
        j = self.jobs["pt-gipgniqc"]
        self.assertEqual(j["phase"], "queued")
        self.assertIsNone(j["started"])
        self.assertEqual(j["wait_s"], NOW - j["created"])
        self.assertIsNone(j["run_s"])

    def test_gpu_counts_and_cpu_specs(self):
        self.assertEqual(self.jobs["pt-rjqimncf"]["gpus"], 2)
        cpu_only = self.jobs["pt-eifemffn"]
        self.assertEqual(cpu_only["gpus"], 0)
        self.assertEqual((cpu_only["cpu"], cpu_only["mem_gib"]), (2.0, 7.0))
        self.assertEqual(cpu_only["quota"], "RESERVED")

    def test_custom_name(self):
        self.assertIn("custom-named-job-01", self.jobs)
        self.assertEqual(self.jobs["custom-named-job-01"]["phase"], "succeeded")

    def test_preempted_flag(self):
        self.assertTrue(self.jobs["pt-ndmffnpq"]["maybe_preempted"])
        self.assertFalse(self.jobs["pt-igqrcnkd"]["maybe_preempted"])  # failed before starting

    def test_suspended_run_time(self):
        j = self.jobs["pt-cjprcbcc"]
        self.assertEqual(j["phase"], "stopped")
        self.assertEqual(j["run_s"], j["suspended"] - j["started"])
        self.assertIsNone(j["completed"])

    def test_mine_false_without_me(self):
        j = normalize_job(self.raw[0], "", NOW)
        self.assertFalse(j["mine"])

    def test_mig_and_multi_role(self):
        raw = {
            "name": "pt-mig", "state": "RUNNING", "create_time": "2026-12-07T10:00:00Z",
            "start_time": "2026-12-07T10:05:00Z",
            "scheduling": {"quota_type": "spot"},
            "roles": [
                {"total_replicas": 2, "image_path": "a/b/img:1",
                 "resource_spec": [{"name": "s1", "description": "d1", "replicas": 2,
                                    "requests": {"cpu": "8", "memory": "64",
                                                 "nvidia.com/mig-3g.40gb": "1"}}]},
                {"total_replicas": 3,
                 "resource_spec": [{"name": "s2", "replicas": 1,
                                    "requests": {"cpu": "4", "memory": "16", "nvidia.com/gpu": "2"}}]},
            ],
        }
        j = normalize_job(raw, ME, NOW)
        self.assertEqual(j["mig"], 2)
        self.assertEqual(j["gpus"], 6)
        self.assertEqual(j["nodes"], 5)
        self.assertEqual(j["ready"], 3)
        self.assertEqual(j["cpu"], 28.0)
        self.assertEqual(j["mem_gib"], 176.0)
        self.assertEqual(j["quota"], "SPOT")
        self.assertEqual(j["spec"], "s1")
        self.assertEqual(j["image"], "img:1")
        self.assertEqual(j["cluster"], "")

    def test_numbers_no_job_can_have(self):
        """One record of somebody must not spoil the sums, nor keep the others out of the database."""
        def counts(replicas, gpus):
            spec = {"replicas": replicas, "requests": {"nvidia.com/gpu": gpus, "cpu": gpus, "memory": gpus}}
            j = normalize_job({"roles": [{"total_replicas": replicas, "resource_spec": [spec]}]}, ME, NOW)
            json.dumps(j, allow_nan=False)
            return j["nodes"], j["ready"], j["gpus"], j["cpu"], j["mem_gib"]
        self.assertEqual(counts(2, "8"), (2, 2, 16, 16, 16))
        for odd in (10 ** 19, 10 ** 400, -3, float("nan"), float("inf"), "9" * 400, "1e9", True, None, [1]):
            n = 1 if odd == "1e9" else 0
            self.assertEqual(counts(2, odd), (2, 2, 2 * n, 2 * n, 2 * n), repr(odd)[:20])
            self.assertEqual(counts(odd, 8), (n, n, 8 * n, 8 * n, 8 * n), repr(odd)[:20])

    def test_text_that_cannot_be_sent(self):
        half = "x\ud800"  # one half of an emoji, as JSON can carry it
        j = normalize_job({"name": half, "uid": half, "display_name": half, "state": half,
                           "ownership": {"user_name": half}, "resource_pool": {"name": half, "display_name": half},
                           "scheduling": {"quota_type": half, "priority": half},
                           "roles": [{"image_path": half, "resource_spec": [{"name": half, "description": half}]}]}, ME, NOW)
        json.dumps(j, ensure_ascii=False).encode("utf-8")
        self.assertEqual((j["display_name"], j["quota"], j["image"]), ("x?", "X?", "x?"))
        self.assertEqual(normalize_job({"display_name": "评测 \U0001f600"}, ME, NOW)["display_name"], "评测 \U0001f600")

    def test_garbage_input(self):
        j = normalize_job({"roles": "x", "ownership": None, "state": None}, ME, NOW)
        self.assertEqual(j["phase"], "unknown")
        self.assertEqual(j["quota"], "UNKNOWN")
        self.assertEqual(j["gpus"], 0)


class TimeAndPhaseTests(unittest.TestCase):
    def test_parse_time(self):
        self.assertEqual(parse_time("2026-12-07T20:30:00Z"), NOW)
        self.assertAlmostEqual(parse_time("2026-12-07T20:30:00.35924Z"), NOW + 0.35924)
        self.assertEqual(parse_time("2026-12-08T04:30:00+08:00"), NOW)
        self.assertEqual(parse_time("2026-12-08T04:30:00+0800"), NOW)
        for bad in (None, "", "garbage", "0001-01-01T00:00:00Z", 12):
            self.assertIsNone(parse_time(bad))

    def test_phase_of(self):
        self.assertEqual(phase_of("STARTING", None, 0), "queued")
        self.assertEqual(phase_of("QUEUEING", None, 0), "queued")
        self.assertEqual(phase_of("STARTING", None, 1), "starting")
        self.assertEqual(phase_of("INIT", 123.0, 0), "starting")
        self.assertEqual(phase_of("RUNNING", 1.0, 1), "running")
        self.assertEqual(phase_of("RESTARTING", 1.0, 1), "recovering")
        self.assertEqual(phase_of("RECOVERING", 1.0, 1), "recovering")
        self.assertEqual(phase_of("SUSPENDING", 1.0, 1), "stopping")
        self.assertEqual(phase_of("DELETING", 1.0, 1), "stopping")
        self.assertEqual(phase_of("SUCCEEDED", 1.0, 1), "succeeded")
        self.assertEqual(phase_of("FAILED", 1.0, 1), "failed")
        self.assertEqual(phase_of("SUSPENDED", None, 0), "stopped")
        self.assertEqual(phase_of("DELETED", None, 0), "deleted")
        self.assertEqual(phase_of("WEIRD", None, 0), "unknown")
        self.assertEqual(set(model.ACTIVE_PHASES), {"queued", "starting", "running", "recovering", "stopping"})

    def test_a_state_that_nobody_knows(self):
        """The run was still there when it was read: until then it went on, and not only until it began."""
        raw = {"name": "pt-x", "uid": "u", "state": "MIGRATING", "create_time": "2026-12-07T10:30:00Z",
               "start_time": "2026-12-07T18:30:00Z", "update_time": "2026-12-07T18:30:00Z"}
        for now in (NOW, NOW + 600):  # it goes on as long as it is seen
            j = normalize_job(raw, ME, now)
            self.assertEqual((j["phase"], j["completed"], j["updated"]), ("unknown", now, NOW - 7200))
            self.assertEqual((model.end_time(j), j["run_s"], j["maybe_preempted"]), (now, now - NOW + 7200, False))
        # What the platform says about the end counts more, and no end comes before the start.
        self.assertEqual(model.end_time(normalize_job(dict(raw, complete_time="2026-12-07T19:30:00Z"), ME, NOW)), NOW - 3600)
        self.assertEqual(model.end_time(normalize_job(dict(raw, suspend_time="2026-12-07T19:30:00Z"), ME, NOW)), NOW - 3600)
        self.assertEqual(normalize_job(raw, ME, NOW - 9000)["run_s"], 0)
        self.assertIsNone(normalize_job(dict(raw, state="RUNNING"), ME, NOW)["completed"])

    def test_mark_lost(self):
        raw = {"name": "pt-x", "uid": "u", "state": "RUNNING", "create_time": "2026-12-07T10:30:00Z",
               "start_time": "2026-12-07T18:30:00Z", "scheduling": {"quota_type": "SPOT"}}
        j = model.mark_lost(normalize_job(raw, ME, NOW + 9000), NOW)
        self.assertEqual((j["phase"], j["state"], j["completed"], j["run_s"], j["wait_s"], j["maybe_preempted"], j["mine"]),
                         ("unknown", "RUNNING", NOW, 7200, 8 * 3600, False, False))
        self.assertEqual(model.mark_lost(normalize_job(raw, ME, NOW), NOW - 9000)["run_s"], 0)
        del raw["start_time"]
        j = model.mark_lost(normalize_job(dict(raw, state="QUEUEING"), ME, NOW + 9000), NOW)
        self.assertEqual((j["phase"], j["completed"], j["run_s"], j["wait_s"]), ("unknown", NOW, None, None))

    def test_mark_deleted(self):
        j = normalize_job(fixture_json("jobs_list.json")[9], ME, NOW)
        model.mark_deleted(j, NOW + 60)
        self.assertEqual((j["state"], j["phase"]), ("DELETED", "deleted"))
        self.assertEqual(j["completed"], NOW + 60)

    def test_mark_deleted_after_gap_ends_when_last_seen(self):
        raw = fixture_json("jobs_list.json")
        running = next(r for r in raw if r["state"] == "RUNNING")
        j = normalize_job(running, ME, NOW)
        model.mark_deleted(j, NOW + 9 * 3600, last_seen=NOW)
        self.assertEqual(j["completed"], NOW)
        self.assertEqual(j["updated"], NOW + 9 * 3600)
        self.assertEqual(model.refresh(j, NOW + 9 * 3600)["run_s"], NOW - j["started"])
        # Never before the job started.
        j = normalize_job(running, ME, NOW)
        model.mark_deleted(j, NOW, last_seen=j["started"] - 600)
        self.assertEqual(j["completed"], j["started"])
        # A queued job that was deleted.
        queued = next(r for r in raw if r["state"] == "STARTING" and "start_time" not in r)
        j = model.mark_deleted(normalize_job(queued, ME, NOW), NOW + 3600, last_seen=NOW)
        self.assertEqual(j["completed"], NOW)

    def test_run_identity(self):
        raw = fixture_json("jobs_list.json")
        j = normalize_job(raw[0], ME, NOW)
        self.assertEqual(j["uid"], raw[0]["uid"])
        self.assertEqual(model.job_key(j), "%s:%s" % (j["name"], raw[0]["uid"]))
        again = dict(raw[0], uid="ffffffffffffffffffffffffffffffff")
        k = normalize_job(again, ME, NOW)
        self.assertNotEqual(model.job_key(k), model.job_key(j))
        self.assertFalse(model.same_run(j, k))
        self.assertTrue(model.same_run(j, normalize_job(raw[0], ME, NOW + 60)))
        no_uid = dict(raw[0])
        del no_uid["uid"]
        n = normalize_job(no_uid, ME, NOW)
        self.assertEqual(n["uid"], "")
        self.assertEqual(model.job_key(n), "%s:%d" % (j["name"], int(j["created"])))
        self.assertTrue(model.same_run(n, j))


class VolumeTests(unittest.TestCase):
    def test_find_volume_from_my_mounts(self):
        raw = fixture_json("jobs_list.json")
        self.assertEqual(find_afs_volume(raw, ME, "/" + ME), "11111111-2222-4333-8444-555555555555")
        self.assertIsNone(find_afs_volume(raw, ME, "/elsewhere"))
        self.assertIsNone(find_afs_volume(raw, "L900000099", "/L900000099"))
        self.assertIsNone(find_afs_volume(raw, "", "/x"))



class NodeGpuTests(unittest.TestCase):
    def raw(self, roles):
        return {"name": "pt-multi001", "state": "RUNNING", "ownership": {"user_name": ME},
                "roles": [{"total_replicas": n, "resource_spec": [{"replicas": n, "requests": {
                    "nvidia.com/gpu": str(g), "cpu": "8", "memory": "64"}}]} for g, n in roles]}

    def test_gpus_per_worker(self):
        j = normalize_job(self.raw([(8, 2)]), ME, NOW)
        self.assertEqual(j["node_gpus"], [[8, 2]])
        self.assertEqual((j["gpus"], j["nodes"]), (16, 2))
        mixed = normalize_job(self.raw([(8, 1), (4, 3), (8, 1)]), ME, NOW)
        self.assertEqual(mixed["node_gpus"], [[8, 2], [4, 3]])
        self.assertEqual(model.node_gpu_pairs(mixed), [(8, 2), (4, 3)])
        cpu = normalize_job(self.raw([(0, 1)]), ME, NOW)
        self.assertEqual(cpu["node_gpus"], [[0, 1]])
        self.assertEqual(normalize_job({"name": "pt-x"}, ME, NOW)["node_gpus"], [])
        for j in by_name(normalize_job(r, ME, NOW) for r in fixture_json("jobs_list.json")).values():
            self.assertEqual(sum(g * n for g, n in j["node_gpus"]), j["gpus"])

    def test_older_records_without_the_field(self):
        self.assertEqual(model.node_gpu_pairs({"gpus": 16, "nodes": 2}), [(8, 2)])
        self.assertEqual(model.node_gpu_pairs({"gpus": 3, "nodes": 2}), [(3, 1)])
        self.assertEqual(model.node_gpu_pairs({"gpus": 0, "nodes": 0}), [])
        self.assertEqual(model.node_gpu_pairs({"gpus": 4, "nodes": 1, "node_gpus": [["x"]]}), [(4, 1)])


if __name__ == "__main__":
    unittest.main()
