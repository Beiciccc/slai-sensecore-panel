import json
import os
import re
import stat
import tempfile
import time
import unittest
from unittest import mock

from _util import NOW, fixture_text

from scpanel.collector import Collector
from scpanel.config import ConfigStore
from scpanel.model import parse_time
from scpanel import sco as sco_mod
from scpanel.sco import Sco, rfc3339
from scpanel.store import Store

ME = "L900000001"
VOLUME = "11111111-2222-4333-8444-555555555555"
AFS_TEMPLATE = fixture_text("afs.txt")


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t is not None else None


def raw_job(name, state, created, user=ME, started=None, completed=None, suspended=None, quota="SPOT",
            gpus=1, cluster="gpu-cluster-a", updated=None, uid=None):
    ready = 1 if started is not None or state == "RUNNING" else 0
    rec = {
        "name": name, "display_name": "exp-" + name[-4:], "state": state,
        "create_time": iso(created), "update_time": iso(updated or completed or suspended or started or created),
        "ownership": {"user_name": user, "user_id": "00000000-0000-4000-8000-000000000001"},
        "resource_pool": {"name": cluster, "display_name": cluster.replace("-", "_")},
        "scheduling": {"quota_type": quota, "priority": "NORMAL"},
        "env": [{"key": "SECRET_TOKEN", "value": "redacted"}],
        "mount": [{"type": "PV_AFS", "id": VOLUME, "subdir": "/" + user, "mount_path": "/mnt/afs"}],
        "roles": [{"name": "Worker", "total_replicas": 1, "image_path": "registry.example.com/x/img:1",
                   "startup_script": "echo QUJD | base64 -d > /tmp/job.sh;bash /tmp/job.sh",
                   "resource_spec": [{"name": "N6lS.Iu.I10.1", "description": "1XN6lS-80GB", "replicas": ready,
                                      "requests": {"cpu": "22", "memory": "230", "nvidia.com/gpu": str(gpus)}}]}],
    }
    for key, value in (("start_time", started), ("complete_time", completed), ("suspend_time", suspended)):
        if value is not None:
            rec[key] = iso(value)
    if uid is not None:
        rec["uid"] = uid
    return rec


class WorldSco(Sco):
    """Answers sco calls from an in-memory set of raw jobs, in the real output formats."""

    def __init__(self):
        Sco.__init__(self, path="/nonexistent/sco")
        self.jobs = {}
        self.calls = []
        self.fail = {}
        self.fail_when = None  # optional predicate on the argument list
        self.afs_used = "1.6 TB"

    def add(self, rec):
        self.jobs[rec["name"]] = rec

    def _exec(self, args, timeout):
        self.calls.append(list(args))
        key = " ".join(args[:3])
        if key in self.fail:
            return 70, "", json.dumps({"level": "error", "message": self.fail[key]}) + "\n"
        if self.fail_when is not None and self.fail_when(args):
            return 70, "", json.dumps({"level": "error", "message": "Error: context deadline exceeded"}) + "\n"
        if key == "acp jobs list":
            opts = dict(a[2:].split("=", 1) for a in args if a.startswith("--") and "=" in a)
            flt = args[args.index("--filter") + 1] if "--filter" in args else ""
            states = set(re.findall(r'state="([A-Z]+)"', flt))
            after = parse_time(opts.get("created-after"))
            user = opts.get("user-name", "")
            items = [r for r in self.jobs.values()
                     if (not states or r["state"] in states)
                     and (after is None or parse_time(r["create_time"]) >= after)
                     and r["ownership"]["user_name"].startswith(user)]
            items.sort(key=lambda r: r["create_time"], reverse=True)
            size, page = int(opts["page-size"]), int(opts["page-token"])
            chunk = items[(page - 1) * size: page * size]
            return (0, json.dumps(chunk), "") if chunk else (0, "No jobs found\n", "")
        if key == "acp jobs describe":
            rec = self.jobs.get(args[3])
            if rec is None:
                return 70, "", fixture_text("error_404.json")
            return 0, json.dumps(dict(rec, AdditionalProperties={}), indent=2), ""
        if key == "acp jobs get-workers":
            return 0, fixture_text("workers.txt"), ""
        if key == "cci apps list":
            return 0, fixture_text("cci.txt"), ""
        if key == "afs dir-quota list":
            return 0, AFS_TEMPLATE.replace("1.6 TB", self.afs_used.ljust(6)), ""
        if args[:1] == ["version"]:
            return 0, "Version: test\n", ""
        return 1, "", json.dumps({"level": "error", "message": "unknown command"})


class RecNotifier:
    def __init__(self):
        self.sent = []

    def send(self, title, body):
        self.sent.append((title, body))
        return True

    def method(self):
        return "test"


class CollectorTestCase(unittest.TestCase):
    config = {"workspace": "demo-ws", "user_name": ME}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigStore(os.path.join(self.tmp.name, "config.json"))
        self.cfg.update(self.config)
        self.store = Store(os.path.join(self.tmp.name, "panel.db"))
        self.sco = WorldSco()
        self.notifier = RecNotifier()
        self.now = [NOW]
        self.col = Collector(self.cfg, self.store, self.sco, self.notifier, clock=lambda: self.now[0])

    def tearDown(self):
        self.col.stop()
        self.store.close()
        self.tmp.cleanup()

    def cycle(self, advance=0, backfill="sync"):
        self.now[0] += advance
        return self.col.run_cycle(backfill=backfill)

    def kinds(self):
        return [e["kind"] for e in self.store.events_after(0, 500)]

    def job_kinds(self):
        return [k for k in self.kinds() if k.startswith("job_")]


class SetupTests(CollectorTestCase):
    config = {}

    def test_setup_required_without_workspace(self):
        snap = self.cycle()
        self.assertTrue(snap["setup_required"])
        self.assertEqual(self.sco.calls, [])
        self.assertEqual(snap["jobs"], [])
        self.assertEqual(snap["alerts"], [])
        for key in ("version", "generated_at", "demo", "config", "sources", "summary", "clusters", "jobs",
                    "recent", "users", "cci_apps", "afs", "alerts", "events"):
            self.assertIn(key, snap)


class TransitionTests(CollectorTestCase):
    def test_baseline_then_running_event_once(self):
        self.sco.add(raw_job("pt-mine0001", "STARTING", NOW - 600))
        self.sco.add(raw_job("pt-other001", "RUNNING", NOW - 7200, user="L900000002", started=NOW - 7000))
        snap = self.cycle()
        self.assertEqual(self.job_kinds(), [])
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual(snap["summary"]["mine"]["queued_jobs"], 1)
        self.assertEqual(snap["summary"]["ws"]["running_jobs"], 1)

        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 600, started=NOW + 20))
        snap = self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_running"])
        self.assertEqual(self.notifier.sent[0][0], "任务开始运行")
        self.assertEqual(snap["summary"]["mine"]["running_jobs"], 1)
        self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_running"])

        # Still inside the incremental window: settled from the list, no describe needed.
        self.sco.add(raw_job("pt-mine0001", "SUCCEEDED", NOW - 600, started=NOW + 20, completed=NOW + 70))
        snap = self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_running", "job_finished"])
        self.assertFalse(any(c[:3] == ["acp", "jobs", "describe"] for c in self.sco.calls))
        self.assertEqual(snap["recent"][0]["name"], "pt-mine0001")

    def test_new_job_seen_running_first_time(self):
        self.cycle()
        self.sco.add(raw_job("pt-fresh001", "RUNNING", NOW + 10, started=NOW + 20))
        self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_running"])

    def test_vanished_job_is_described(self):
        self.sco.add(raw_job("pt-old00001", "RUNNING", NOW - 5 * 3600, started=NOW - 4 * 3600))
        self.cycle()
        self.sco.add(raw_job("pt-old00001", "FAILED", NOW - 5 * 3600, started=NOW - 4 * 3600,
                             completed=NOW + 10))
        snap = self.cycle(30)
        self.assertTrue(any(c[:4] == ["acp", "jobs", "describe", "pt-old00001"] for c in self.sco.calls))
        self.assertEqual(self.store.get_job("pt-old00001")["phase"], "failed")
        self.assertEqual(self.col.stats["described"], 1)
        self.assertEqual(self.job_kinds(), ["job_failed"])
        self.assertEqual(self.notifier.sent[-1][0], "闲时任务结束（可能被回收）")
        self.assertEqual(snap["summary"]["mine"]["failed_24h"], 1)
        self.assertEqual(snap["summary"]["mine"]["maybe_preempted_24h"], 1)

    def test_vanished_job_404_is_deleted(self):
        self.sco.add(raw_job("pt-gone0001", "RUNNING", NOW - 5 * 3600, started=NOW - 4 * 3600))
        self.cycle()
        del self.sco.jobs["pt-gone0001"]
        snap = self.cycle(30)
        job = self.store.get_job("pt-gone0001")
        self.assertEqual((job["state"], job["phase"]), ("DELETED", "deleted"))
        self.assertEqual(self.col.stats["deleted"], 1)
        self.assertEqual(self.store.active_names(), {})
        self.assertEqual(self.job_kinds(), ["job_stopped"])
        self.assertEqual(snap["summary"]["ws"]["running_jobs"], 0)
        self.cycle(30)
        self.assertEqual(sum(1 for c in self.sco.calls if c[:3] == ["acp", "jobs", "describe"]), 1)

    def test_deletion_noticed_after_long_gap_ends_when_last_seen(self):
        self.sco.add(raw_job("pt-gone0001", "RUNNING", NOW - 2 * 3600, started=NOW - 3600, gpus=8))
        snap = self.cycle()
        self.assertEqual(snap["summary"]["mine"]["gpu_hours_24h"], 8.0)
        # Deleted, then the computer slept for nine hours.
        del self.sco.jobs["pt-gone0001"]
        snap = self.cycle(9 * 3600)
        job = self.store.get_job("pt-gone0001")
        self.assertEqual((job["phase"], job["completed"]), ("deleted", NOW))
        self.assertEqual(snap["summary"]["mine"]["gpu_hours_24h"], 8.0)
        self.assertEqual(snap["users"][0]["gpu_hours_24h"], 8.0)
        self.assertEqual(snap["recent"][0]["completed"], NOW)
        self.assertEqual(snap["recent"][0]["run_s"], 3600)
        row = next(c for c in snap["clusters"] if c["name"] == "gpu-cluster-a")
        self.assertEqual(row["finished_1h"], 0)

    def test_reused_custom_name_is_a_new_run(self):
        name = "my-sft-run"
        self.cycle()
        t = NOW + 10
        self.sco.add(raw_job(name, "STARTING", t, uid="a" * 32))
        self.cycle(30)
        self.sco.add(raw_job(name, "RUNNING", t, started=t + 40, uid="a" * 32))
        self.cycle(30)
        self.sco.add(raw_job(name, "SUCCEEDED", t, started=t + 40, completed=t + 1240, uid="a" * 32))
        self.cycle(1800)
        self.assertEqual(self.job_kinds(), ["job_running", "job_finished"])
        # Deleted, then submitted again under the same name.
        t2 = self.now[0] + 60
        self.sco.add(raw_job(name, "STARTING", t2, uid="b" * 32))
        self.cycle(90)
        self.sco.add(raw_job(name, "RUNNING", t2, started=t2 + 60, uid="b" * 32))
        self.cycle(90)
        self.sco.add(raw_job(name, "SUCCEEDED", t2, started=t2 + 60, completed=t2 + 1860, uid="b" * 32))
        snap = self.cycle(1800)
        self.assertEqual(self.job_kinds(), ["job_running", "job_finished", "job_running", "job_finished"])
        self.assertEqual([t for t, _ in self.notifier.sent if t.startswith("任务")],
                         ["任务开始运行", "任务已完成", "任务开始运行", "任务已完成"])
        runs = [j for j in snap["recent"] if j["name"] == name]
        self.assertEqual(sorted(j["uid"] for j in runs), ["a" * 32, "b" * 32])
        self.assertEqual(snap["summary"]["mine"]["finished_24h"], 2)
        self.assertEqual(snap["summary"]["mine"]["gpu_hours_24h"], 0.83)  # 20 + 30 minutes

    def test_reused_name_while_the_old_run_was_active(self):
        name = "my-sft-run"
        self.sco.add(raw_job(name, "RUNNING", NOW - 3600, started=NOW - 3000, uid="a" * 32))
        self.cycle()
        self.sco.add(raw_job(name, "STARTING", NOW + 20, uid="b" * 32))  # the old run is gone
        snap = self.cycle(30)
        old, _ = self.store.get_run(name + ":" + "a" * 32)
        self.assertEqual((old["phase"], old["completed"]), ("deleted", NOW))
        self.assertEqual(self.store.active_runs(), {name + ":" + "b" * 32: (name, ME)})
        self.assertEqual(self.job_kinds(), ["job_stopped"])
        mine = snap["summary"]["mine"]
        self.assertEqual((mine["queued_jobs"], mine["running_jobs"]), (1, 0))
        self.cycle(30)
        self.assertEqual(sum(1 for c in self.sco.calls if c[:3] == ["acp", "jobs", "describe"]), 1)

    def test_long_gap_does_not_announce_what_changed_meanwhile(self):
        for i in range(4):
            self.sco.add(raw_job("pt-run0000%d" % i, "RUNNING", NOW - 3600, started=NOW - 3000,
                                 quota="RESERVED" if i == 0 else "SPOT"))
        self.sco.add(raw_job("pt-que00001", "STARTING", NOW - 600))
        self.cycle()
        self.cycle(30)
        sent = len(self.notifier.sent)
        # The computer sleeps for ten hours while the panel keeps running; everything ends
        # meanwhile and more jobs come and go.
        t = self.now[0]
        for i in range(4):
            self.sco.add(raw_job("pt-run0000%d" % i, "FAILED" if i % 2 else "SUCCEEDED", NOW - 3600,
                                 started=NOW - 3000, completed=t + 3600,
                                 quota="RESERVED" if i == 0 else "SPOT"))
        self.sco.add(raw_job("pt-que00001", "SUCCEEDED", NOW - 600, started=t + 600, completed=t + 7200))
        self.sco.add(raw_job("pt-new00001", "SUCCEEDED", t + 3 * 3600, started=t + 3 * 3600 + 60,
                             completed=t + 5 * 3600))
        self.sco.add(raw_job("pt-new00002", "RUNNING", t + 9 * 3600, started=t + 9 * 3600 + 60))
        self.cycle(10 * 3600)
        self.cycle(30)
        self.assertEqual(self.job_kinds(), [])
        self.assertEqual(len(self.notifier.sent), sent)
        # What changes after waking up is announced as usual.
        self.sco.add(raw_job("pt-new00002", "SUCCEEDED", t + 9 * 3600, started=t + 9 * 3600 + 60,
                             completed=self.now[0] + 10))
        self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_finished"])

    def test_new_jobs_list_outage_keeps_announcing(self):
        # The list of new jobs (and so the backfill) keeps failing for over an hour while the
        # active list works. My job starts meanwhile and must still be announced.
        self.sco.add(raw_job("pt-wait0001", "QUEUEING", NOW - 600))
        self.cycle()
        self.cycle(30)
        synced = self.now[0]
        self.sco.fail_when = lambda args: (args[:3] == ["acp", "jobs", "list"] and "--filter" not in args
                                           and any(a.startswith("--created-after=") for a in args))
        gap_at = synced + 3630  # first round more than an hour after the last good list
        for _ in range(140):
            snap = self.cycle(30)
            src = snap["sources"]["jobs_recent"]
            self.assertTrue(snap["sources"]["jobs_active"]["ok"])
            self.assertFalse(src["ok"])
            if self.now[0] >= gap_at:
                # The refill was restarted once; its failure stays visible instead of being
                # reset every round.
                self.assertFalse(src["backfill"]["done"])
                self.assertIn("error", src["backfill"])
        self.sco.add(raw_job("pt-wait0001", "RUNNING", NOW - 600, started=self.now[0] + 10))
        self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_running"])
        self.assertEqual(self.notifier.sent[-1][0], "任务开始运行")
        # Once the list works again it continues from where the gap was handed to the backfill.
        self.sco.fail_when = None
        self.sco.calls = []
        snap = self.cycle(30)
        lists = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "list"] and "--filter" not in c]
        self.assertIn("--created-after=%s" % rfc3339(gap_at - 600), lists[0])
        self.assertTrue(snap["sources"]["jobs_recent"]["ok"])
        snap = self.cycle(300)  # the refill retries on its own schedule
        self.assertTrue(snap["sources"]["jobs_recent"]["backfill"]["done"])

    def test_long_outage_of_the_active_list_starts_a_new_baseline(self):
        for i in range(3):
            self.sco.add(raw_job("pt-run0000%d" % i, "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        self.cycle(30)
        self.sco.fail["acp jobs list"] = "Error: dial tcp: i/o timeout"
        for _ in range(130):
            self.cycle(30)
        t = self.now[0]
        for i in range(3):
            self.sco.add(raw_job("pt-run0000%d" % i, "SUCCEEDED", NOW - 3600, started=NOW - 3000,
                                 completed=t - 600))
        del self.sco.fail["acp jobs list"]
        snap = self.cycle(30)
        self.cycle(30)
        self.assertEqual(snap["summary"]["mine"]["finished_24h"], 3)
        self.assertEqual(self.job_kinds(), [])
        self.assertNotIn("任务已完成", [title for title, _ in self.notifier.sent])

    def test_notification_toggle(self):
        self.cfg.update({"notify": {"job_running": False}})
        self.cycle()
        self.sco.add(raw_job("pt-fresh001", "RUNNING", NOW + 10, started=NOW + 20))
        self.cycle(30)
        self.assertEqual(self.job_kinds(), ["job_running"])
        self.assertEqual(self.notifier.sent, [])

    def test_queue_long_once_and_not_for_baseline(self):
        self.cfg.update({"notify": {"queue_long_minutes": 30}})
        self.sco.add(raw_job("pt-q0000001", "STARTING", NOW - 20 * 60))
        self.sco.add(raw_job("pt-q0000002", "STARTING", NOW - 3 * 3600))  # already long at start
        self.cycle()
        snap = self.cycle(15 * 60)
        self.assertEqual(self.kinds().count("queue_long"), 1)
        long = [e for e in self.store.events_after(0, 100) if e["kind"] == "queue_long"]
        self.assertEqual(long[0]["job"], "pt-q0000001")
        self.cycle(60)
        self.assertEqual(self.kinds().count("queue_long"), 1)
        self.assertEqual(sum(1 for a in snap["alerts"] if a["kind"] == "queue_long"), 2)

    def test_reserved_idle(self):
        self.cycle()
        self.cycle(5 * 60)
        self.assertNotIn("reserved_idle", self.kinds())
        snap = self.cycle(6 * 60)
        self.assertEqual(self.kinds().count("reserved_idle"), 1)
        self.assertIn("reserved_idle", [a["kind"] for a in snap["alerts"]])
        self.assertTrue(self.notifier.sent[-1][1].startswith("已 11 分钟没有标准资源任务在跑"))
        self.cycle(60)
        self.assertEqual(self.kinds().count("reserved_idle"), 1)
        t = self.now[0]
        self.sco.add(raw_job("pt-res00001", "RUNNING", t, quota="RESERVED", started=t + 5))
        snap = self.cycle(30)
        self.assertNotIn("reserved_idle", [a["kind"] for a in snap["alerts"]])
        self.sco.add(raw_job("pt-res00001", "SUCCEEDED", t, quota="RESERVED", started=t + 5, completed=t + 40))
        self.cycle(30)
        self.cycle(11 * 60)
        self.assertEqual(self.kinds().count("reserved_idle"), 2)


class SourceTests(CollectorTestCase):
    def test_failure_is_isolated_and_reported(self):
        snap = self.cycle()
        self.assertEqual(len(snap["cci_apps"]), 20)
        self.sco.fail["cci apps list"] = "500 Internal Server Error"
        snap = self.cycle(61)
        cci = snap["sources"]["cci"]
        self.assertFalse(cci["ok"])
        self.assertTrue(cci["stale"])
        self.assertEqual(cci["error_kind"], "server")
        self.assertEqual(len(snap["cci_apps"]), 20)  # last good data kept
        self.assertTrue(snap["sources"]["jobs_active"]["ok"])
        self.assertIn("source_error", [a["kind"] for a in snap["alerts"]])
        self.assertNotIn("source_error", self.kinds())
        self.cycle(30)
        self.cycle(30)
        self.assertEqual(self.kinds().count("source_error"), 1)
        self.cycle(30)
        self.assertEqual(self.kinds().count("source_error"), 1)
        del self.sco.fail["cci apps list"]
        snap = self.cycle(30)
        self.assertTrue(snap["sources"]["cci"]["ok"])
        self.assertIn("source_recovered", self.kinds())

    def test_jobs_failure_keeps_last_active(self):
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        self.sco.fail["acp jobs list"] = "401 Unauthorized"
        snap = self.cycle(30)
        self.assertFalse(snap["sources"]["jobs_active"]["ok"])
        self.assertEqual(snap["sources"]["jobs_active"]["error_kind"], "auth")
        self.assertEqual(snap["summary"]["ws"]["running_jobs"], 1)

    def test_incremental_watermark(self):
        self.sco.add(raw_job("pt-new00001", "STARTING", NOW - 100))
        self.sco.add(raw_job("pt-new00002", "STARTING", NOW - 50))
        self.cycle()
        self.assertEqual(self.store.kv_get("ws:watermark"), NOW - 50)
        self.sco.calls = []
        self.cycle(30)
        lists = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "list"] and "--filter" not in c]
        self.assertIn("--created-after=%s" % rfc3339(NOW - 350), lists[0])

    def test_long_gap_triggers_backfill_not_huge_incremental(self):
        self.cycle()
        self.assertTrue(self.store.kv_get("ws:backfill_done"))
        self.sco.add(raw_job("pt-gap00001", "SUCCEEDED", NOW + 2 * 3600, started=NOW + 2 * 3600 + 60,
                             completed=NOW + 3 * 3600))
        self.sco.calls = []
        snap = self.cycle(5 * 3600)
        recent_calls = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "list"] and "--filter" not in c]
        self.assertIn("--created-after=%s" % rfc3339(self.now[0] - 600), recent_calls[0])
        self.assertTrue(snap["sources"]["jobs_recent"]["backfill"]["done"])
        self.assertIn("pt-gap00001", [j["name"] for j in snap["recent"]])

    def test_quiet_workspace_does_not_refill(self):
        self.sco.add(raw_job("pt-new00001", "STARTING", NOW - 100))
        self.cycle()
        for _ in range(5):
            self.cycle(20 * 60)  # no new jobs for 100 minutes, but the panel kept running
        backfills = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "list"]
                     and any(a.startswith("--created-after=%s" % rfc3339(NOW - 48 * 3600)[:13]) for a in c)]
        self.assertEqual(len(backfills), 1)
        lists = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "list"] and "--filter" not in c]
        self.assertIn("--created-after=%s" % rfc3339(NOW - 400), lists[-1])

    def test_backfill(self):
        self.sco.add(raw_job("pt-hist0001", "SUCCEEDED", NOW - 10 * 3600, started=NOW - 9 * 3600,
                             completed=NOW - 8 * 3600))
        snap = self.cycle()
        self.assertEqual([j["name"] for j in snap["recent"]], ["pt-hist0001"])
        self.assertTrue(snap["sources"]["jobs_recent"]["backfill"]["done"])
        self.assertEqual(snap["sources"]["jobs_recent"]["backfill"]["pages"], 1)
        self.assertEqual(snap["summary"]["mine"]["finished_24h"], 1)
        self.assertEqual(snap["users"][0]["gpu_hours_24h"], 1.0)

    def test_backfill_counts_jobs_created_before_the_window(self):
        # Created 12 h ago, ran from 10 h to 2 h ago on 4 GPUs.
        self.sco.add(raw_job("pt-a0000001", "SUCCEEDED", NOW - 12 * 3600, started=NOW - 10 * 3600,
                             completed=NOW - 2 * 3600, gpus=4))
        # Created 30 h ago, queued 20 h, ran from 10 h to 1 h ago on 1 GPU.
        self.sco.add(raw_job("pt-b0000001", "SUCCEEDED", NOW - 30 * 3600, started=NOW - 10 * 3600,
                             completed=NOW - 3600))
        # Ended long before the window.
        self.sco.add(raw_job("pt-c0000001", "SUCCEEDED", NOW - 70 * 3600, started=NOW - 69 * 3600,
                             completed=NOW - 60 * 3600))
        snap = self.cycle()
        mine = snap["summary"]["mine"]
        self.assertEqual((mine["gpu_hours_24h"], mine["finished_24h"]), (41.0, 2))
        self.assertEqual(snap["users"][0]["gpu_hours_24h"], 41.0)
        self.assertEqual(self.store.get_job("pt-b0000001")["phase"], "succeeded")
        self.assertIsNone(self.store.get_job("pt-c0000001"))
        backfill = [c for c in self.sco.calls if "--created-after=%s" % rfc3339(NOW - 48 * 3600) in c]
        self.assertEqual(len(backfill), 1)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW - 48 * 3600)

    def test_coverage_from(self):
        snap = self.cycle(backfill="skip")
        self.assertIsNone(snap["sources"]["jobs_recent"]["coverage_from"])
        snap = self.cycle(30)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW + 30 - 48 * 3600)
        # A gap the refill still overlaps keeps the earlier start.
        snap = self.cycle(5 * 3600)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW + 30 - 48 * 3600)
        # A gap longer than the refill leaves a hole: coverage starts again with the refill.
        snap = self.cycle(3 * 86400)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], self.now[0] - 48 * 3600)
        # Never before what the retention period keeps.
        self.cfg.update({"retention_days": 1})
        snap = self.cycle(30)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], self.now[0] - 86400)

    def test_backfill_in_thread(self):
        self.sco.add(raw_job("pt-hist0001", "SUCCEEDED", NOW - 10 * 3600, started=NOW - 9 * 3600,
                             completed=NOW - 8 * 3600))
        self.col.run_cycle(backfill="thread")
        self.col._backfill_thread.join(10)
        self.assertEqual(self.store.get_job("pt-hist0001")["phase"], "succeeded")
        self.assertEqual(self.store.kv_get("ws:backfill_done")["jobs"], 1)

    def test_afs_autodetect(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000))
        snap = self.cycle()
        self.assertEqual(self.cfg.get()["afs_volume_id"], VOLUME)
        self.assertIn("afs_detected", self.kinds())
        self.assertEqual(snap["afs"]["used_text"], "1.6 TB")
        self.assertEqual(snap["afs"]["dir"], "/" + ME)
        self.assertTrue(snap["sources"]["afs"]["ok"])

    def test_afs_samples_reset_when_directory_or_volume_changes(self):
        self.cfg.update({"afs_volume_id": VOLUME})
        for _ in range(3):
            self.cycle(301)
        self.assertEqual(len(self.store.afs_samples_since(0)), 3)
        self.cfg.update({"afs_dir": "/" + ME + "/sub"})
        snap = self.cycle(30)
        self.assertEqual(len(self.store.afs_samples_since(0)), 1)
        self.assertIsNotNone(snap["afs"])
        self.assertIsNone(snap["afs"]["growth_bytes_per_day"])
        self.cycle(301)
        self.assertEqual(len(self.store.afs_samples_since(0)), 2)
        # Also when the change is made while the panel is not running.
        self.col.stop()
        self.cfg.update({"afs_volume_id": "22222222-3333-4444-8555-666666666666"})
        sco, sco.jobs = WorldSco(), self.sco.jobs
        self.sco = sco
        self.col = Collector(self.cfg, self.store, self.sco, self.notifier, clock=lambda: self.now[0])
        self.cycle(30)
        self.assertEqual(len(self.store.afs_samples_since(0)), 1)
        self.assertEqual(self.store.kv_get("ws:afs_target"),
                         ["22222222-3333-4444-8555-666666666666", "/" + ME + "/sub"])

    def test_afs_high_crossing(self):
        self.cfg.update({"afs_volume_id": VOLUME, "notify": {"afs_warn_pct": 80}})
        self.cycle()
        self.sco.afs_used = "2.0 TB"
        snap = self.cycle(301)
        self.assertEqual(self.kinds().count("afs_high"), 1)
        self.assertIn("afs_high", [a["kind"] for a in snap["alerts"]])
        self.cycle(301)
        self.assertEqual(self.kinds().count("afs_high"), 1)
        self.sco.afs_used = "1.0 TB"
        self.cycle(301)
        self.sco.afs_used = "2.1 TB"
        self.cycle(301)
        self.assertEqual(self.kinds().count("afs_high"), 2)

    def test_afs_high_at_start_is_baseline(self):
        self.cfg.update({"afs_volume_id": VOLUME, "notify": {"afs_warn_pct": 70}})
        self.cycle()
        self.cycle(301)
        self.assertNotIn("afs_high", self.kinds())

    def test_workspace_change_clears_cache(self):
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        self.cycle(30)
        self.assertEqual(len(self.store.history_since(0)), 2)
        self.cfg.update({"workspace": "other-ws"})
        self.cycle(30)
        self.assertEqual(len(self.store.history_since(0)), 1)
        self.assertEqual(self.store.kv_get("workspace"), "other-ws")

    def test_no_private_data_in_snapshot_or_database(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.sco.add(raw_job("pt-gone0001", "RUNNING", NOW - 5 * 3600, started=NOW - 4 * 3600, user="L900000002"))
        self.cycle()
        del self.sco.jobs["pt-gone0001"]
        snap = self.cycle(30)
        blob = json.dumps(snap, ensure_ascii=False)
        self.store.close()
        db = b""
        for suffix in ("", "-wal"):
            path = os.path.join(self.tmp.name, "panel.db" + suffix)
            if os.path.exists(path):
                with open(path, "rb") as f:
                    db += f.read()
        self.store = Store(os.path.join(self.tmp.name, "panel.db"))
        for needle in ("startup_script", "base64 -d", '"env"', "SECRET_TOKEN", "/tmp/job.sh"):
            self.assertNotIn(needle, blob)
            self.assertNotIn(needle.encode(), db)


class IdleSco(WorldSco):
    """WorldSco whose GPU query reports one idle GPU and one busy GPU."""

    def __init__(self):
        WorldSco.__init__(self)
        self.tty_calls = []

    def _exec_tty(self, args, script, timeout):
        from scpanel.sco import MARK_APPS, MARK_BEGIN, MARK_END, MARK_GPU
        self.tty_calls.append(list(args))
        rows = ["0, NVIDIA H100 80GB HBM3, GPU-a, 0, 0, 300, 81559, 30, 70.00, 700.00",
                "1, NVIDIA H100 80GB HBM3, GPU-b, 90, 40, 70000, 81559, 70, 650.00, 700.00"]
        return "\r\n".join([MARK_BEGIN, MARK_GPU] + rows + [MARK_APPS, MARK_END]) + "\r\n"


class GpuCollectorTests(CollectorTestCase):
    def setUp(self):
        CollectorTestCase.setUp(self)
        # The stand-in answers the query itself, so this runs on systems without a pseudo-terminal too.
        patcher = mock.patch.object(sco_mod, "tty_supported", lambda: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sco = IdleSco()
        self.col = Collector(self.cfg, self.store, self.sco, self.notifier, clock=lambda: self.now[0])
        self.col.gpu.supported = True

    def test_snapshot_has_my_node_mix_and_gpu_status(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=8))
        self.sco.add(raw_job("pt-mine0002", "QUEUEING", NOW - 600, gpus=2))
        self.sco.add(raw_job("pt-other001", "RUNNING", NOW - 3600, started=NOW - 3000, user="L900000002", gpus=4))
        snap = self.cycle()
        run = snap["node_mix"]["running"]
        self.assertEqual((run["nodes"], run["gpus"]), (1, 8))
        self.assertEqual(next(r for r in run["by_gpus"] if r["gpus"] == 8)["nodes"], 1)
        self.assertEqual(snap["node_mix"]["queued"]["gpus"], 2)
        self.assertEqual(snap["gpu"]["summary"]["gpus"], 0)
        self.assertEqual(self.sco.tty_calls, [])  # a collection round never execs
        self.assertNotIn("acp jobs get-workers", [" ".join(c[:3]) for c in self.sco.calls])

    def test_idle_gpus_become_an_alert_and_no_notification_by_default(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.cycle()
        self.col.gpu.run_round()
        self.now[0] += 300
        self.col.gpu.run_round()
        snap = self.cycle(1)
        alerts = [a for a in snap["alerts"] if a["kind"] == "gpu_idle"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["job"], "pt-mine0001")
        self.assertEqual(snap["gpu"]["summary"]["idle_gpus"], 1)
        self.assertEqual(snap["node_mix"]["running"]["models"][0]["name"], "H100 80GB HBM3")
        self.assertNotIn("gpu_idle", self.kinds())
        self.assertEqual(self.notifier.sent, [])
        # Only the Running worker of the fixture was sampled, and only my job.
        self.assertTrue(all(a[4].endswith("-worker-0") for a in self.sco.tty_calls))

    def test_idle_notification_when_turned_on(self):
        self.cfg.update({"notify": {"gpu_idle": True}})
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.cycle()
        for _ in range(3):
            self.col.gpu.run_round()
            self.now[0] += 300
        self.assertEqual(self.kinds().count("gpu_idle"), 1)
        self.assertEqual(len(self.notifier.sent), 1)
        self.assertIn("可能空闲", self.notifier.sent[0][0])

    def test_workspace_change_resets_sampling(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.cycle()
        self.col.gpu.run_round()
        self.assertEqual(self.cycle(1)["gpu"]["summary"]["gpus"], 2)
        self.cfg.update({"workspace": "other-ws"})
        snap = self.cycle(30)
        self.assertEqual(snap["gpu"]["summary"]["gpus"], 0)
        self.assertIsNone(snap["gpu"]["round"])

    def test_account_change_clears_the_gpu_figures(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.cycle()
        self.col.gpu.run_round()
        self.assertEqual(len(self.store.gpu_history_since(0)), 1)
        self.assertEqual(len(self.store.latest_gpu_nodes(0)), 1)
        jobs_before = len(self.store.jobs_in_window(0))
        self.cfg.update({"user_name": "L900000099"})
        snap = self.cycle(30)
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertEqual(self.store.latest_gpu_nodes(0), [])
        self.assertIsNone(snap["gpu"]["round"])
        self.assertEqual(snap["gpu"]["summary"]["gpus"], 0)
        # Same workspace: the job cache stays.
        self.assertEqual(len(self.store.jobs_in_window(0)), jobs_before)

    def test_account_changed_while_the_panel_was_not_running(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.cycle()
        self.col.gpu.run_round()
        self.col.stop()
        self.cfg.update({"user_name": "L900000099"})
        self.col = Collector(self.cfg, self.store, self.sco, self.notifier, clock=lambda: self.now[0])
        self.col.gpu.supported = True
        snap = self.cycle(60)
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertIsNone(snap["gpu"]["round"])
        # Restarting with the same account keeps them.
        self.col.gpu.run_round()
        self.col.stop()
        self.col = Collector(self.cfg, self.store, self.sco, self.notifier, clock=lambda: self.now[0])
        self.col.gpu.supported = True
        self.cycle(60)
        self.assertEqual(len(self.store.gpu_history_since(0)), 1)

    def test_doctor_reports_gpu_sampling(self):
        from scpanel import collector as collector_mod
        # A stand-in path: the check must not depend on sco being installed on this machine.
        self.sco.executable = lambda: "/fake/sco"
        checks = {c["name"]: c for c in collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)}
        c = checks["显卡采样"]
        supported = collector_mod.tty_supported()
        if supported:
            self.assertTrue(c["ok"])
            self.assertIn("只读 exec", c["detail"])
        else:
            self.assertFalse(c["ok"])
            self.assertTrue(c["warn"])
        self.cfg.update({"gpu": {"enabled": False}})
        checks = {c["name"]: c for c in collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)}
        if supported:
            self.assertIn("关闭", checks["显卡采样"]["detail"])
        self.assertEqual(self.sco.tty_calls, [])

    def test_doctor_without_sco_still_says_when_sampling_cannot_work_here(self):
        from scpanel import collector as collector_mod
        self.sco.executable = lambda: None
        with mock.patch.object(collector_mod, "tty_supported", lambda: False):
            checks = collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)
        self.assertEqual([c["name"] for c in checks], ["找到 sco", "显卡采样"])
        self.assertFalse(checks[1]["ok"])
        self.assertTrue(checks[1]["warn"])
        self.assertIn("本平台暂不支持显卡采样", checks[1]["detail"])
        # Where exec can run, a missing sco is the only thing reported.
        with mock.patch.object(collector_mod, "tty_supported", lambda: True):
            checks = collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)
        self.assertEqual([c["name"] for c in checks], ["找到 sco"])


class StopTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "uses a shell script as sco")
    def test_stop_kills_running_sco_calls(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "sco")
            with open(script, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nsleep 30\n")
            os.chmod(script, stat.S_IRWXU)
            cfg = ConfigStore(os.path.join(d, "config.json"))
            cfg.update({"workspace": "demo-ws", "user_name": ME, "sco_path": script})
            store = Store(os.path.join(d, "panel.db"))
            sco = Sco(script)
            col = Collector(cfg, store, sco)
            try:
                col.start()
                deadline = time.time() + 10
                while not sco._procs and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(sco._procs)
                t0 = time.time()
                col.stop()
                self.assertLess(time.time() - t0, 3)
                col._thread.join(5)
                self.assertFalse(col._thread.is_alive())
                self.assertEqual(sco._procs, set())
            finally:
                col.stop()
                store.close()


if __name__ == "__main__":
    unittest.main()
