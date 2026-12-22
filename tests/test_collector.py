import errno
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
import unittest
from unittest import mock

from _util import NOW, fixture_text, full_disk

from scpanel import analytics, collector as collector_mod, insights, model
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
    # Not the schedulers of the person who runs the tests.
    config = {"workspace": "demo-ws", "user_name": ME, "pool": {"enabled": False}}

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


class ScoLineTests(CollectorTestCase):
    """A command that a person copies from a page has to ask the same sco as the panel."""

    def line(self, found="/opt/my tools/sco"):
        with mock.patch("scpanel.sco.find_executable", return_value=found) as find:
            config = self.cycle()["config"]
        return find, config["sco_command"], config["sco_flags"]

    def test_the_program_and_the_profile(self):
        self.assertEqual(self.line()[1:], ("'/opt/my tools/sco'", "") if os.name == "posix" else (
            "& '/opt/my tools/sco'", ""))
        self.cfg.update({"profile": "work", "sco_path": "/opt/x/sco"})
        find, command, flags = self.line("/opt/x/sco")
        self.assertEqual((command.replace("& ", "").strip("'"), flags), ("/opt/x/sco", " --profile=work"))
        find.assert_called_with("/opt/x/sco")
        self.assertEqual(self.line(None)[1:], ("", " --profile=work"))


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
        self.assertEqual(self.notifier.sent, [("任务开跑", "exp-0001 在集群 A 开跑，用 1 张闲时卡，等了 10 分钟")])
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
        mine = snap["summary"]["mine"]
        self.assertEqual([mine[k] for k in ("failed_24h", "reclaimed_24h", "maybe_preempted_24h")], [0, 1, 1])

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
                         ["任务开跑", "任务跑完", "任务开跑", "任务跑完"])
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
        self.assertEqual(self.notifier.sent[-1][0], "任务开跑")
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
        self.assertNotIn("任务跑完", [title for title, _ in self.notifier.sent])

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
        self.assertEqual(self.notifier.sent[0], ("请求等得太久", "exp-0001 在集群 A 等了 35 分钟，到了我设的提醒时间"))

    def test_what_is_usual_where_a_request_waits(self):
        for i in range(12):  # others got one card there after 78 minutes
            t = NOW - 86400 + i * 3600
            self.sco.add(raw_job("pt-other%03d" % i, "SUCCEEDED", t, user="L900000002", started=t + 4680,
                                 completed=t + 9000))
        self.sco.add(raw_job("pt-q0000001", "STARTING", NOW - 7170))
        self.cycle()
        self.cycle(30)
        self.assertEqual(self.notifier.sent, [
            ("请求等得太久", "exp-0001 等了 2 小时，到了我设的提醒时间。集群 A 要 1 张的请求一般等 1.3 小时")])
        with mock.patch.object(self.col.answers, "value", side_effect=ZeroDivisionError):
            self.assertIsNone(self.col._usual_wait("pt-q0000001"))  # the warning is told all the same

    def test_reserved_idle(self):
        self.cycle()
        self.cycle(5 * 60)
        self.assertNotIn("reserved_idle", self.kinds())
        snap = self.cycle(6 * 60)
        self.assertEqual(self.kinds().count("reserved_idle"), 1)
        self.assertIn("reserved_idle", [a["kind"] for a in snap["alerts"]])
        self.assertEqual(self.notifier.sent, [("标准卡空着", "已经 11 分钟没有任务在用")])
        self.cycle(60)
        self.assertEqual(self.kinds().count("reserved_idle"), 1)
        t = self.now[0]
        self.sco.add(raw_job("pt-res00001", "RUNNING", t, quota="RESERVED", started=t + 5))
        snap = self.cycle(30)
        self.assertNotIn("reserved_idle", [a["kind"] for a in snap["alerts"]])
        self.sco.add(raw_job("pt-res00001", "SUCCEEDED", t, quota="RESERVED", started=t + 5, completed=t + 40))
        self.cycle(30)
        # A debug job on standard resources does not use the quota: the card is still free.
        self.sco.add(raw_job("pt-dbg00001", "RUNNING", t + 40, quota="RESERVED", started=t + 60, cluster="debug-cluster-a"))
        self.cycle(11 * 60)
        self.assertEqual(self.kinds().count("reserved_idle"), 2)


class NewsTests(CollectorTestCase):
    """What is told of my runs, and when. What the page 事件 shows does not depend on it."""

    def setUp(self):
        CollectorTestCase.setUp(self)
        self.cfg.update({"reserved_quota_gpus": 0})

    def begin(self, mine=6, others=3, way="each", **notify):
        """Runs of mine and of somebody else on one cluster, a round to get to know them, and the time after it."""
        self.cfg.update({"notify": dict(notify, digest=way)})
        for i in range(mine):
            self.sco.add(raw_job("pt-mine%04d" % i, "RUNNING", NOW - 7200, started=NOW - 7000))
        for i in range(others):
            self.sco.add(raw_job("pt-other%03d" % i, "RUNNING", NOW - 7200, started=NOW - 7000, user="L900000002"))
        self.cycle()

    def end(self, name, state="FAILED", ago=5):
        rec = self.sco.jobs[name]
        t = self.now[0] - ago
        rec.update(state=state, complete_time=iso(t), update_time=iso(t))

    def lose(self, mine, others=0):
        for i in mine:
            self.end("pt-mine%04d" % i)
        for i in range(others):
            self.end("pt-other%03d" % i)

    def rounds(self, seconds, step=30):
        """Rounds until ``seconds`` later; what was told meanwhile."""
        before = len(self.notifier.sent)
        for _ in range(int(seconds / step)):
            self.cycle(step)
        return self.notifier.sent[before:]

    def test_the_losses_of_a_wave_are_one_message(self):
        self.begin()
        self.now[0] += 30
        self.lose(range(4), others=3)
        self.cycle()
        self.assertEqual(self.job_kinds(), ["job_failed"] * 4)  # the page shows each of them at once
        self.now[0] += 30
        self.lose((4, 5))
        self.cycle()
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual(self.rounds(150), [
            ("集群 A 已经收回我的 6 张", "到现在为止，别人的也收回了 3 张。我的都是 exp 的")])
        # Two of them are queued again.
        for i in range(2):
            self.sco.add(dict(raw_job("pt-again%03d" % i, "QUEUEING", self.now[0]), display_name="exp-000%d" % i))
        self.assertEqual(self.rounds(3600), [
            ("4 个被收回的任务没有再排队", "集群 A 的回收潮 10 分钟前结束。exp-0004 跑了 2 小时，exp-0005 跑了 2 小时，还有 2 个")])
        self.assertEqual(self.job_kinds(), ["job_failed"] * 6)

    def test_a_loss_that_comes_alone_waits_until_that_is_certain(self):
        self.begin()
        self.now[0] += 30
        self.lose((0,))
        self.cycle()
        self.assertEqual(self.rounds(240), [])
        self.assertEqual(self.rounds(120), [
            ("闲时任务被收回", "exp-0000 在集群 A 跑了 2 小时。平台不说原因，程序自己出错也会这样")])
        self.assertEqual(self.rounds(3600), [])

    def test_ten_minutes_in_one_message(self):
        self.begin(way="10min")
        self.now[0] += 30
        self.end("pt-mine0000", "SUCCEEDED")
        self.end("pt-mine0001", "SUCCEEDED")
        self.cycle()
        self.now[0] += 60
        self.lose((2,))
        self.sco.add(raw_job("pt-mine0009", "RUNNING", self.now[0] - 50, started=self.now[0] - 5))
        self.cycle()
        self.assertEqual(self.rounds(480), [])
        self.assertEqual(self.rounds(90), [("10 分钟里 4 件事", "1 个开跑，2 个跑完，1 个被收回")])
        self.assertEqual(sorted(self.job_kinds()), ["job_failed", "job_finished", "job_finished", "job_running"])

    def test_only_waves(self):
        self.begin(way="waves")
        self.now[0] += 30
        self.end("pt-mine0000", "SUCCEEDED")
        self.lose((1, 2, 3), others=3)
        self.cycle()
        told = self.rounds(900)
        self.assertEqual([title for title, _ in told], ["集群 A 已经收回我的 3 张", "3 个被收回的任务没有再排队"])
        self.lose((4,))
        self.assertEqual(self.rounds(1200), [])
        self.assertEqual(len(self.job_kinds()), 5)

    def test_what_has_a_switch(self):
        self.begin(job_finished=False, job_reclaimed=False)
        self.now[0] += 30
        self.end("pt-mine0000", "SUCCEEDED")
        self.end("pt-mine0001", "SUSPENDED")
        self.lose((2, 3, 4), others=3)
        self.sco.add(raw_job("pt-res00001", "RUNNING", self.now[0] - 50, quota="RESERVED", started=self.now[0] - 5))
        self.cycle()
        self.assertEqual(self.rounds(60), [])
        self.end("pt-res00001")
        self.assertEqual([title for title, _ in self.rounds(1500)], ["任务失败"])
        self.assertEqual(self.notifier.sent[0], ("任务开跑", "exp-0001 在集群 A 开跑，用 1 张标准卡，等了不到 1 分钟"))

    def test_what_was_held_back_when_it_was_switched_off(self):
        self.begin()
        self.now[0] += 30
        self.lose((0, 1, 2), others=3)
        self.cycle()
        self.cfg.update({"notify": {"job_reclaimed": False}})
        self.assertEqual(self.rounds(1200), [])
        self.cfg.update({"notify": {"job_reclaimed": True}})
        self.lose((3, 4, 5))
        self.sco.jobs["pt-mine0003"]["roles"][0]["resource_spec"][0]["requests"]["nvidia.com/gpu"] = "4"
        self.assertEqual(len(self.rounds(300)), 1)
        self.cfg.update({"notify": {"job_reclaimed": False}})  # nor what would follow a wave
        self.assertEqual(self.rounds(1200), [])
        self.cfg.update({"notify": {"job_reclaimed": True}})
        self.sco.add(raw_job("pt-mine0009", "RUNNING", self.now[0], started=self.now[0]))
        self.cycle(30)
        self.end("pt-mine0009", ago=0)
        self.cycle(30)
        self.cfg.update({"notify": {"enabled": False}})
        self.assertEqual(self.rounds(900), [])
        self.assertEqual(self.col.messages()["open"], [])

    def test_closing_the_panel_loses_nothing(self):
        self.begin(way="10min")
        self.now[0] += 30
        self.lose((0, 1, 2), others=3)
        self.end("pt-mine0003", "SUCCEEDED")
        self.cycle()
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual([m["title"] for m in self.col.messages()["open"]], ["集群 A 已经收回我的 3 张", "任务跑完"])
        self.col.stop()
        told = [title for title, _ in self.notifier.sent]
        self.assertEqual(told, ["集群 A 已经收回我的 3 张", "任务跑完"])
        self.col.last_words()  # once is enough
        self.assertEqual((len(self.notifier.sent), self.col.messages()["open"]), (2, []))
        # The next one that is started knows of the wave.
        jobs, self.sco = self.sco.jobs, WorldSco()
        self.sco.jobs = jobs
        self.col = Collector(self.cfg, self.store, self.sco, self.notifier, clock=lambda: self.now[0])
        self.cycle(20)
        self.lose((4,))
        self.assertEqual([title for title, _ in self.rounds(1200)], ["4 个被收回的任务没有再排队"])

    def test_a_wave_is_told_by_one_copy_of_the_panel(self):
        self.begin()
        other = RecNotifier()
        copy = Collector(self.cfg, self.store, self.sco, other, clock=lambda: self.now[0])
        try:
            copy.run_cycle(backfill="skip")
            self.now[0] += 30
            self.lose((0, 1), others=3)
            self.cycle()
            copy.run_cycle(backfill="skip")
            self.now[0] += 30
            self.lose((2, 3))
            copy.run_cycle(backfill="skip")  # this time the other one is the first to see it
            self.cycle()
            for _ in range(40):
                self.now[0] += 30
                copy.run_cycle(backfill="skip")
                self.cycle()
        finally:
            copy.stop()
        self.assertEqual(sorted(title for title, _ in self.notifier.sent + other.sent),
                         ["4 个被收回的任务没有再排队", "集群 A 已经收回我的 4 张"])

    def test_another_account(self):
        self.begin()
        self.now[0] += 30
        self.lose((0,))
        self.cycle()
        self.cfg.update({"user_name": "L900000002"})
        self.cycle(30)
        self.assertEqual([title for title, _ in self.notifier.sent], ["闲时任务被收回"])
        self.assertEqual(self.rounds(1200), [])

    def test_for_a_shell_that_shows_them_itself(self):
        self.begin()
        self.now[0] += 30
        self.end("pt-mine0000", "SUCCEEDED")
        self.end("pt-mine0001", "SUCCEEDED")
        self.lose((2,))
        self.cycle()
        got = self.col.messages()
        self.assertEqual([(m["id"], m["t"], m["title"], m["job"]) for m in got["messages"]],
                         [(1, NOW + 30, "任务跑完", "pt-mine0000"), (2, NOW + 30, "任务跑完", "pt-mine0001")])
        self.assertEqual(got["open"], [{"title": "闲时任务被收回", "job": "pt-mine0002", "shown": True,
                                        "body": "exp-0002 在集群 A 跑了 2 小时。平台不说原因，程序自己出错也会这样"}])
        self.assertEqual([m["id"] for m in self.col.messages(after=1)["messages"]], [2])
        self.assertEqual(self.col.messages(after=2)["messages"], [])
        self.assertTrue(self.col.tell("测试通知", "通知是好的"))  # as the button on the page 设置 does
        self.assertEqual(self.col.messages(after=2)["messages"][0]["id"], 3)

    def test_the_demo_shows_nothing(self):
        """What happens there is made up. It is noted down, and only what a person asks for goes to the desktop."""
        self.col.demo = True
        self.begin()
        self.now[0] += 30
        self.end("pt-mine0000", "SUCCEEDED")
        self.lose((1, 2, 3), others=3)
        self.cycle()
        self.assertEqual([(m["title"], m["shown"]) for m in self.col.messages()["open"]], [("集群 A 已经收回我的 3 张", False)])
        self.rounds(900)
        self.col.stop()
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual([(m["title"], m["shown"]) for m in self.col.messages()["messages"]],
                         [("任务跑完", False), ("集群 A 已经收回我的 3 张", False), ("3 个被收回的任务没有再排队", False)])
        self.assertTrue(self.col.tell("测试通知", "通知是好的", asked=True))
        self.assertEqual((self.notifier.sent, self.col.messages()["messages"][-1]["shown"]), ([("测试通知", "通知是好的")], True))

    def test_a_mistake_in_it_costs_nothing_else(self):
        self.begin()
        self.lose((0,))
        with mock.patch.object(self.col.digest, "due", side_effect=ZeroDivisionError), \
                self.assertLogs("scpanel.collector"):
            snap = self.cycle(30)
        self.assertEqual((snap["generated_at"], snap["stopped"], self.job_kinds()), (NOW + 30, False, ["job_failed"]))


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
        said = "平台出错了：500 Internal Server Error"
        self.assertEqual([(a["title"], a["body"]) for a in snap["alerts"] if a["kind"] == "source_error"],
                         [("取不到 CCI 容器", said)])
        self.assertNotIn("source_error", self.kinds())
        self.cycle(30)
        self.cycle(30)
        self.assertEqual(self.kinds().count("source_error"), 1)
        self.cycle(30)
        self.assertEqual(self.kinds().count("source_error"), 1)
        del self.sco.fail["cci apps list"]
        snap = self.cycle(30)
        self.assertTrue(snap["sources"]["cci"]["ok"])
        self.assertEqual([(e["kind"], e["title"], e["body"]) for e in self.store.recent_events(9)][:2],
                         [("source_recovered", "又取到 CCI 容器了", "之前连续 4 轮没取到"),
                          ("source_error", "取不到 CCI 容器", "连续 3 轮没取到。" + said)])

    def test_jobs_failure_keeps_last_active(self):
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        self.sco.fail["acp jobs list"] = "401 Unauthorized"
        snap = self.cycle(30)
        self.assertFalse(snap["sources"]["jobs_active"]["ok"])
        self.assertEqual(snap["sources"]["jobs_active"]["error_kind"], "auth")
        self.assertEqual(snap["summary"]["ws"]["running_jobs"], 1)

    def test_a_record_that_cannot_be_read(self):
        for n in (1, 2, 3):
            self.sco.add(raw_job("pt-run0000%d" % n, "RUNNING", NOW - 3600, started=NOW - 3000))
        self.sco.add(raw_job("pt-end00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        real = model.normalize_job

        def broken(raw, *args):
            if raw["name"] in ("pt-run00002", "pt-end00001"):
                raise RecursionError
            return real(raw, *args)
        self.sco.jobs["pt-end00001"]["state"] = "FAILED"  # not in the list of active jobs any more: it is described
        with mock.patch.object(model, "normalize_job", broken):
            snap = self.cycle(30)
        self.assertEqual([j["name"] for j in snap["jobs"]], ["pt-run00001", "pt-run00003"])
        self.assertTrue(snap["sources"]["jobs_active"]["ok"])
        self.assertEqual((snap["collector"]["skipped"], snap["collector"]["describe_failed"]), (1, 2))
        self.assertEqual(self.cycle(30)["collector"]["skipped"], 0)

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
        # So does a longer one: the refill goes back to where the list stopped.
        stopped = self.now[0]
        snap = self.cycle(3 * 86400)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW + 30 - 48 * 3600)
        self.assertTrue(any("--created-after=%s" % rfc3339(stopped - 300) in c for c in self.sco.calls))
        # What is older than the panel keeps is not fetched again. Coverage starts there.
        snap = self.cycle(20 * 86400)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], self.now[0] - 14 * 86400)
        self.assertTrue(any("--created-after=%s" % rfc3339(self.now[0] - 14 * 86400) in c for c in self.sco.calls))
        # Never before what the retention period keeps.
        self.cfg.update({"retention_days": 1})
        snap = self.cycle(30)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], self.now[0] - 86400)

    def test_a_refill_that_fails_goes_on_from_the_same_place(self):
        self.cycle()
        self.sco.add(raw_job("pt-gap00001", "SUCCEEDED", NOW + 3600, started=NOW + 3660, completed=NOW + 7200))
        self.sco.fail_when = lambda args: args[:3] == ["acp", "jobs", "list"] and "--filter" not in args
        snap = self.cycle(4 * 86400)
        self.assertIsNone(self.store.kv_get("ws:backfill_done"))
        # The computer sleeps for two more days before it has worked.
        self.sco.fail_when = None
        snap = self.cycle(2 * 86400)
        self.assertTrue(snap["sources"]["jobs_recent"]["backfill"]["done"])
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW - 48 * 3600)
        self.assertEqual(self.store.get_job("pt-gap00001")["phase"], "succeeded")
        self.assertIsNone(self.store.kv_get("ws:backfill_from"))

    def test_a_refill_ends_at_the_page_limit(self):
        self.cycle()
        for i in range(6):
            self.sco.add(raw_job("pt-gap0000%d" % i, "SUCCEEDED", NOW + i * 3600, started=NOW + i * 3600 + 60,
                                 completed=NOW + i * 3600 + 120))
        real = self.sco.list_jobs
        with mock.patch.object(collector_mod, "BACKFILL_MAX_PAGES", 2), mock.patch.object(
                self.sco, "list_jobs", lambda ws, **kw: real(ws, **dict(kw, page_size=2))):
            snap = self.cycle(3 * 86400)
        # Four of the six were fetched, the newest first. What was before is not known in full any more.
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW + 2 * 3600)
        self.assertIsNone(self.store.get_job("pt-gap00001"))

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
        said = ("AFS 快满了", "已用 91%，2.0 TB / 2.2 TB")  # one percentage everywhere, a whole one
        self.assertEqual([(a["title"], a["body"]) for a in snap["alerts"] if a["kind"] == "afs_high"], [said])
        self.assertEqual([x for x in self.notifier.sent if "AFS" in x[0]], [said])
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


def named(rec, label):
    rec["display_name"] = label
    return rec


class StorageTests(CollectorTestCase):
    """What happens when the database cannot be written, or a round fails for another reason."""

    def alerts(self, snap):
        return [(a["kind"], a["body"]) for a in snap["alerts"] if a["kind"].endswith("_error")]

    def test_the_numbers_go_on(self):
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        self.sco.add(raw_job("pt-run00002", "RUNNING", NOW + 10, started=NOW + 20))
        with full_disk(self.store):
            snap = self.cycle(30)
            self.assertEqual(snap["generated_at"], NOW + 30)
            self.assertEqual({j["name"] for j in snap["jobs"]}, {"pt-run00001", "pt-run00002"})
            self.assertEqual((snap["summary"]["mine"]["running_jobs"], snap["stopped"]), (2, False))
            self.assertEqual({s["ok"] for s in snap["sources"].values()}, {True})
            self.assertEqual(self.alerts(snap), [("store_error", "磁盘满了。现在的卡和排队的请求照常更新，历史会缺这一段。")])
            # Nobody has to wait for the news until there is room again. One notification is enough, though.
            self.cycle(30)
            self.assertEqual([title for title, _ in self.notifier.sent], ["任务开跑"])
        snap = self.cycle(30)
        self.assertEqual(self.alerts(snap), [])
        self.assertEqual(self.store.active_names().keys(), {"pt-run00001", "pt-run00002"})
        self.assertEqual(self.store.kv_get("ws:synced_at"), NOW + 90)

    def test_what_only_the_database_remembers_is_told_once(self):
        """Every GPU round looks at an idle card again, and nothing but the stored event says that it was told."""
        self.cycle()

        def tell(card):
            return self.col.gpu.emit(self.cfg.get(), self.now[0], "gpu_idle", "warn", "有卡没在算", card, dedupe=card)
        with full_disk(self.store):
            self.assertEqual([tell("a"), tell("a"), tell("b")], [True, False, True])
        self.assertEqual([tell("a"), tell("a")], [False, False])
        self.assertEqual([body for _, body in self.notifier.sent], ["a", "b"])
        self.assertEqual([e["body"] for e in self.store.recent_events(5)], ["a"])

    def test_what_could_not_be_stored_is_fetched_again(self):
        self.cycle()
        self.sco.add(raw_job("pt-new00001", "SUCCEEDED", NOW + 5, started=NOW + 10, completed=NOW + 25))
        self.sco.add(raw_job("pt-new00002", "STARTING", NOW + 20))
        with full_disk(self.store):
            self.cycle(30)
        self.assertIsNone(self.store.get_job("pt-new00001"))
        self.cycle(30)
        self.assertEqual(self.store.get_job("pt-new00001")["phase"], "succeeded")
        # A pause as long as this is refilled as if the panel had been closed.
        with full_disk(self.store):
            for _ in range(3):
                self.cycle(3000)
        self.sco.add(raw_job("pt-gap00001", "FAILED", NOW + 3000, started=NOW + 3600, completed=NOW + 5000))
        self.cycle(30)
        self.assertEqual(self.store.get_job("pt-gap00001")["phase"], "failed")

    def test_nothing_is_asked_in_vain(self):
        for i in range(3):
            self.sco.add(raw_job("pt-gone000%d" % i, "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle(backfill="skip")
        self.sco.jobs.clear()
        self.sco.calls = []
        with full_disk(self.store):
            for _ in range(3):
                snap = self.cycle(30)
        self.assertEqual(snap["jobs"], [])
        self.assertEqual([c for c in self.sco.calls if c[:3] == ["acp", "jobs", "describe"]], [])
        # The history is fetched once, and then not again for a while.
        lists = [c for c in self.sco.calls if c[:3] == ["acp", "jobs", "list"] and "--filter" not in c]
        self.assertEqual(sum("--created-after=%s" % rfc3339(NOW + 30 - 48 * 3600) in c for c in lists), 1)
        self.assertEqual(snap["sources"]["jobs_recent"]["backfill"],
                         {"done": False, "pages": 1, "jobs": 0, "error": "磁盘满了"})
        self.cycle(300)
        self.assertEqual(self.store.active_names(), {})
        self.assertTrue(self.store.kv_get("ws:backfill_done"))

    def test_not_before_it_is_known_whose_jobs_they_are(self):
        """What is stored for a workspace whose name is not would later be taken for that of another one."""
        with full_disk(self.store):
            self.assertRaises(sqlite3.OperationalError, self.cycle)
        self.assertEqual(self.sco.calls, [])
        self.assertEqual(self.alerts(self.col.snapshot()), [("collect_error", "磁盘满了。页面上是之前取到的数。")])
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.assertEqual(len(self.cycle(30)["jobs"]), 1)
        self.cfg.update({"workspace": "other-ws"})
        with full_disk(self.store):
            self.assertRaises(sqlite3.OperationalError, self.cycle, 30)
        self.assertEqual(self.store.active_names().keys(), {"pt-run00001"})
        self.sco.jobs.clear()
        self.assertEqual(self.cycle(30)["jobs"], [])
        self.assertEqual(self.store.active_names(), {})

    def test_settings_that_cannot_be_written(self):
        self.cycle()
        with mock.patch.object(os, "replace", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            self.cfg.update({"poll_seconds": 77})
            self.col.settings_changed()
            want = [("config_error", "磁盘满了。现在按新的设置运行，重启面板后会变回原来的。")]
            self.assertEqual(self.alerts(self.col.snapshot()), want)
            snap = self.cycle(30)
            self.assertEqual((self.alerts(snap), snap["config"]["poll_seconds"]), (want, 77))
        self.assertEqual(self.alerts(self.cycle(30)), [])
        self.assertEqual(ConfigStore(self.cfg.path).get()["poll_seconds"], 77)

    def test_why_something_went_wrong(self):
        for error, text in ((sqlite3.OperationalError("database or disk is full"), "磁盘满了"),
                            (sqlite3.OperationalError("database is locked"), "数据库正被另一个程序占用"),
                            (sqlite3.OperationalError("attempt to write a readonly database"), "数据库文件不能写"),
                            (sqlite3.OperationalError("disk I/O error"), "磁盘读写出错"),
                            (sqlite3.DatabaseError("database disk image is malformed"), "数据库文件坏了"),
                            (OSError(errno.EROFS, "Read-only file system"), "磁盘是只读的"),
                            (sco_mod.ScoError("auth", "请检查 AccessKey"), "请检查 AccessKey"),
                            (OSError("odd"), "内部错误：OSError"), (KeyError("full"), "内部错误：KeyError")):
            self.assertEqual(collector_mod.fault_text(error), text)

    def test_a_round_that_fails(self):
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 3600, started=NOW - 3000))
        self.cycle()
        with mock.patch.object(self.store, "jobs_in_window", side_effect=sqlite3.DatabaseError(
                "database disk image is malformed")):
            self.assertRaises(sqlite3.DatabaseError, self.cycle, 30)
        snap = self.col.snapshot()
        self.assertEqual((snap["generated_at"], len(snap["jobs"]), snap["stopped"]), (NOW, 1, True))
        self.assertEqual(self.alerts(snap), [("collect_error", "数据库文件坏了。页面上是之前取到的数。")])
        self.assertEqual({s["stale"] for s in snap["sources"].values()}, {False})  # it is only 30 seconds old
        self.cycle(30)
        snap = self.col.snapshot()
        self.assertEqual((self.alerts(snap), snap["stopped"]), ([], False))

    def test_a_collection_that_stopped_looks_old(self):
        self.cycle()
        self.now[0] += 120
        self.assertEqual({s["stale"] for s in self.col.snapshot()["sources"].values()}, {False})
        self.now[0] += 1
        snap = self.col.snapshot()
        self.assertEqual({name: s["stale"] for name, s in snap["sources"].items()},
                         {"jobs_active": True, "jobs_recent": True, "cci": False, "afs": False})
        self.assertEqual((snap["generated_at"], snap["stopped"], self.alerts(snap)), (NOW, True, []))
        self.assertFalse(self.col.snapshot() is self.col._snapshot)
        self.assertFalse(self.col._snapshot["stopped"])  # what is kept is still that of the last round

    def test_after_every_round(self):
        seen = []

        def look():
            seen.append(self.col._failed)
            if len(seen) == 2:
                self.col._stop.set()
            self.col.wake()
        self.col.on_round = look
        with mock.patch.object(self.store, "jobs_in_window", side_effect=(ZeroDivisionError, [])):
            self.col._loop()
        self.assertEqual(seen, ["内部错误：ZeroDivisionError", None])


class ProjectTests(CollectorTestCase):
    rules = [{"id": "agent", "name": "Agent RL", "prefixes": ["agent-"], "slot": 2}]

    def add(self, name, label, state="RUNNING", hours=2.0, ago=0.0, **kw):
        """A job that was asked for ``hours`` hours ago, started a minute later and ended ``ago`` hours ago."""
        t = self.now[0]
        over = state not in ("RUNNING", "QUEUEING")
        self.sco.add(named(raw_job(name, state, t - hours * 3600, completed=t - ago * 3600 if over else None,
                                   started=None if state == "QUEUEING" else t - hours * 3600 + 60, **kw), label))

    def fill(self):
        self.cfg.update({"projects": self.rules})
        self.add("pt-a1", "agent-1", gpus=2)
        self.add("pt-a2", "Agent-2", "QUEUEING", gpus=4)
        self.add("pt-a3", "agent-3", "FAILED", 5, 1)
        self.add("pt-a4", "agent-4", "FAILED", 4, 2, quota="RESERVED")
        for i in range(3):
            self.add("pt-r%d" % i, "RM_%d" % i, "SUCCEEDED", 7, 3 + i)
        self.add("pt-x1", "一次性测试", "SUCCEEDED", 3, 1)
        self.add("pt-y1", "agent-9", user="L900000002")

    def test_every_job_of_mine_has_a_project(self):
        self.fill()
        snap = self.cycle()
        self.assertEqual({j["name"]: j["project"] for j in snap["jobs"]}, {"pt-a1": "agent", "pt-a2": "agent", "pt-y1": None})
        self.assertEqual({j["name"]: j["project"] for j in snap["recent"]},
                         {"pt-a3": "agent", "pt-a4": "agent", "pt-r0": "rm", "pt-r1": "rm", "pt-r2": "rm", "pt-x1": "other"})
        self.assertEqual({j["serving"] for j in snap["jobs"] + snap["recent"]}, {None})
        self.assertEqual([(p["id"], p["name"], p["slot"], p["auto"]) for p in snap["projects"]],
                         [("rm", "RM", 0, True), ("agent", "Agent RL", 2, False), ("other", "其他", None, True)])
        agent = next(p for p in snap["projects"] if p["id"] == "agent")
        self.assertEqual([agent[k] for k in ("running_jobs", "running_gpus", "queued_jobs", "queued_gpus", "finished_24h",
                                             "failed_24h", "reclaimed_24h")], [1, 2, 1, 4, 0, 1, 1])
        self.assertEqual((agent["sampled_gpus"], agent["util"], agent["serving_gpus"]), (0, None, None))
        # The parts make the whole.
        mine = snap["summary"]["mine"]
        for key in ("running_jobs", "running_gpus", "queued_jobs", "queued_gpus", "finished_24h", "failed_24h",
                    "reclaimed_24h"):
            self.assertEqual(sum(p[key] for p in snap["projects"]), mine[key], key)
        self.assertAlmostEqual(sum(p["gpu_hours_24h"] for p in snap["projects"]), mine["gpu_hours_24h"], places=1)

    def test_only_what_there_is_something_of(self):
        self.fill()
        self.cycle()
        snap = self.cycle(26 * 3600)
        # Of the reward models nothing is left in the last 24 hours, nor in any list. Their colour is kept.
        self.assertEqual([p["id"] for p in snap["projects"]], ["agent"])
        self.assertEqual(self.store.kv_get("ws:project_slots")["rm"]["slot"], 0)

    def test_colours_survive_a_restart(self):
        for name in ("first", "second"):
            self.add("pt-%s" % name, name + "-1")
            self.cycle(30)
        self.assertEqual([(p["id"], p["slot"]) for p in self.cycle(30)["projects"]], [("first", 0), ("second", 1)])
        self.col.stop()
        sco, sco.jobs = WorldSco(), {"pt-second": self.sco.jobs["pt-second"]}
        self.col = Collector(self.cfg, self.store, sco, self.notifier, clock=lambda: self.now[0])
        self.assertEqual(self.col.snapshot()["projects"], [])  # before the first round
        rows = {p["id"]: p["slot"] for p in self.cycle(30)["projects"]}
        self.assertEqual((rows["second"], "first" in rows), (1, False))

    def test_nothing_is_written_when_nothing_changed(self):
        self.add("pt-a1", "agent-1")
        self.cycle()
        with mock.patch.object(self.store, "kv_set", wraps=self.store.kv_set) as kv_set:
            self.cycle(30)
        self.assertNotIn("ws:project_slots", [c[0][0] for c in kv_set.call_args_list])

    def test_new_rules_show_at_once(self):
        self.fill()
        self.cycle()
        calls = len(self.sco.calls)
        self.now[0] += 5
        self.cfg.update({"projects": [{"id": "all", "name": "全部", "prefixes": ["agent", "rm"]}]})
        self.col._wake.clear()
        self.col.settings_changed()
        snap = self.col.snapshot()
        self.assertEqual((snap["generated_at"], len(self.sco.calls)), (NOW + 5, calls))
        self.assertEqual([p["id"] for p in snap["projects"]], ["all", "other"])
        self.assertTrue(self.col._wake.is_set())
        # The jobs are those of the old account until the next round.
        self.now[0] += 5
        self.cfg.update({"user_name": "L900000002"})
        self.col.settings_changed()
        self.assertEqual(self.col.snapshot()["generated_at"], NOW + 5)
        snap = self.cycle()
        self.assertEqual({j["name"]: j["project"] for j in snap["jobs"]}, {"pt-a1": None, "pt-a2": None, "pt-y1": "all"})

    def test_without_an_account(self):
        self.fill()
        self.cfg.update({"user_name": ""})
        snap = self.cycle()
        self.assertEqual((snap["projects"], {j["project"] for j in snap["jobs"]}), ([], {None}))


class PoolTests(CollectorTestCase):
    """Three schedulers: line-a lends a node to line-b, and line-c has nothing running."""

    def setUp(self):
        CollectorTestCase.setUp(self)
        self.dir = os.path.join(self.tmp.name, "relay")
        os.mkdir(self.dir)
        self.cfg.update({"pool": {"enabled": True, "dir": self.dir},
                         "projects": [{"id": "agent", "name": "Agent RL", "prefixes": ["agent-"]},
                                      {"id": "rm", "name": "奖励模型", "prefixes": ["line-b", "rm-"]}]})
        for i in range(3):
            self.sco.add(named(raw_job("pt-a%d" % i, "RUNNING", NOW - 7200, started=NOW - 7000), "agent-%d" % i))
        self.sco.add(named(raw_job("pt-b0", "RUNNING", NOW - 7200, started=NOW - 7000, gpus=2), "line-b-0"))
        self.status("line-a", {"pt-a0": "line-b", "pt-a1": None, "pt-gone": "line-b"}, card="pt-a0")
        self.status("line-b")

    def status(self, line, jobs=None, card=None):
        data = {"at": self.now[0], "project": line, "template": "2026-12-17a", "workspace": "demo-ws",
                "jobs": {name: {"slot": "s1", "state": "RUNNING", "serving": to,
                                "serves": {to: [NOW - 600, NOW - 30]} if to else {}}
                         for name, to in (jobs or {}).items()}}
        if card:
            data["card"] = {"job": card, "state": "RUNNING", "serving": data["jobs"][card]["serving"],
                            "since": NOW - 7200}
        with open(os.path.join(self.dir, line + ".json"), "w", encoding="utf-8") as f:
            json.dump(data, f)

    def view(self, snap):
        return ({r["line"]: r["project"] for r in snap["pool"]["lines"]}, {j["name"]: j["serving"] for j in snap["jobs"]},
                {p["id"]: (p["running_gpus"], p["serving_gpus"]) for p in snap["projects"]})

    def test_whom_a_card_works_for(self):
        snap = self.cycle()
        lines, serving, gpus = self.view(snap)
        self.assertEqual(lines, {"line-a": "agent", "line-b": "rm"})
        self.assertEqual(serving, {"pt-a0": "rm", "pt-a1": None, "pt-a2": None, "pt-b0": None})
        self.assertEqual(gpus, {"agent": (3, 2), "rm": (2, 3)})
        self.assertEqual(snap["pool"]["standard"], {"job": "pt-a0", "owner": "line-a", "serving": "line-b", "since": NOW - 600})

    def test_every_round_notes_what_is_lent(self):
        self.col.snapshot()  # nothing is known before the first round
        self.assertEqual(self.store.lending_since(0), (None, []))
        self.cycle()
        self.status("line-a", {"pt-a0": None})
        self.cycle(60)
        lent = [s for s in self.store.lending_since(0)[1] if s.job == "pt-a0"]
        self.assertEqual([(s.owner, s.line, s.first, s.open) for s in lent], [("line-a", "line-b", NOW - 600, 0)])

    def test_a_line_that_nobody_knows(self):
        self.status("line-a", {"pt-a0": "line-z"})
        snap = self.cycle()
        self.assertEqual(self.view(snap)[1]["pt-a0"], "line-z")
        self.assertEqual(self.view(snap)[2], {"agent": (3, 2), "rm": (2, 2)})

    def test_a_line_keeps_its_project_while_nothing_of_it_runs(self):
        self.cycle()
        self.sco.jobs.pop("pt-b0")
        lines, serving, gpus = self.view(self.cycle(30))
        self.assertEqual((lines["line-b"], serving["pt-a0"], gpus["rm"]), ("rm", "rm", (0, 1)))
        # But not one that is gone.
        self.cfg.update({"projects": [{"id": "all", "name": "全部", "prefixes": ["line", "agent"]}]})
        lines, serving, _ = self.view(self.cycle(30))
        self.assertEqual((lines, serving["pt-a0"]), ({"line-a": "all", "line-b": None}, "line-b"))

    def test_nothing_about_it(self):
        self.cfg.update({"pool": {"enabled": False}})
        snap = self.cycle()
        self.assertEqual((snap["pool"], {j["serving"] for j in snap["jobs"]}), (None, {None}))
        self.assertEqual({p["serving_gpus"] for p in snap["projects"]}, {None})
        self.cfg.update({"pool": {"enabled": True}})
        self.assertIsNone(self.cycle(3600)["pool"])  # the schedulers have stopped


class DailyUsageTests(CollectorTestCase):
    def setUp(self):
        CollectorTestCase.setUp(self)
        self.today = analytics.day_start(NOW)

    def day(self, back):
        return analytics.day_name(analytics.day_start(NOW, -back) + 43200)

    def hours(self, project=""):
        """``{days before NOW: GPU hours}``."""
        rows = {r["day"]: r["gpu_hours"] for r in self.store.usage_since("2000-01-01") if r["project"] == project}
        return {back: rows[self.day(back)] for back in range(-9, 120) if self.day(back) in rows}

    def older_version(self, days=6):
        """The database of a panel that has known everything for ``days`` days and has no daily usage."""
        rec = named(raw_job("pt-long0001", "RUNNING", self.today - 9 * 86400, started=self.today - 9 * 86400, gpus=2),
                    "agent-1")
        self.sco.add(rec)
        self.store.upsert_jobs([model.normalize_job(rec, ME, NOW)], seen=NOW)
        for key, value in (("workspace", "demo-ws"), ("user_name", ME), ("ws:backfill_done", {"t": NOW}),
                           ("ws:coverage_from", analytics.day_start(NOW, -days)), ("ws:synced_at", NOW - 60)):
            self.store.kv_set(key, value)

    def spoil(self, *backs):
        row = self.store.usage_since(self.day(0))[0]
        self.store.upsert_usage([dict(row, day=self.day(back), project="", gpu_hours=-1.0) for back in backs])

    def test_the_history_before_the_table_is_kept(self):
        self.older_version()
        for hour, util in ((1, 80.0), (2, 40.0)):  # what an older version kept of the samples
            self.store.add_gpu_point({"t": analytics.day_start(NOW, -3) + hour * 3600, "util": util, "gpus": 2})
        self.cycle()
        hours = self.hours()
        self.assertEqual(sorted(hours), [0, 1, 2, 3, 4, 5, 6])
        self.assertEqual({hours[back] for back in range(1, 7)}, {48.0})
        self.assertEqual(self.hours("agent"), hours)
        rows = {(r["day"], r["project"]): r["util_hours"] for r in self.store.usage_since("2000-01-01")}
        self.assertEqual((rows[self.day(3), ""], rows[self.day(3), "agent"], rows[self.day(2), ""]), (28.8, None, None))

    def test_once_an_hour(self):
        self.older_version()
        self.cycle()
        self.spoil(0, 1, 2)
        self.cycle(3590)
        self.assertEqual([self.hours()[back] for back in (0, 1, 2)], [-1, -1, -1])
        self.now[0] = NOW + 3600
        self.cycle()
        # What was written for the day before yesterday stays.
        hours = self.hours()
        self.assertEqual((hours[1] if self.day(0) == analytics.day_name(self.now[0]) else 48, hours[2]), (48, -1))
        self.assertGreater(hours[0], 0)

    def test_after_a_pause(self):
        self.older_version()
        self.cycle()
        self.cycle(5 * 86400)
        hours = self.hours()
        self.assertEqual(sorted(hours), list(range(-5, 7)))
        self.assertEqual({hours[back] for back in range(-4, 7)}, {48.0})

    def test_not_while_a_refill_is_under_way(self):
        self.cycle(backfill="skip")
        self.assertEqual(self.hours(), {})
        self.cycle(30)
        self.assertEqual(sorted(self.hours()), [0, 1])  # 48 hours back
        self.cycle(3 * 86400, backfill="skip")
        self.assertEqual(sorted(self.hours()), [0, 1])

    def test_other_rules(self):
        self.older_version()
        self.cycle()
        self.cfg.update({"projects": [{"id": "rl", "name": "强化学习", "prefixes": ["agent"]}]})
        self.cycle(30)
        self.assertEqual((self.hours("agent"), sorted(self.hours("rl"))), ({}, [0, 1, 2, 3, 4, 5, 6]))

    def test_to_keep_more_brings_nothing_back(self):
        """The runs of the days before are gone. What was written down about these days must not go with them."""
        self.older_version(days=20)
        self.cfg.update({"retention_days": 7})
        self.cycle()
        self.assertEqual(self.hours()[6], 48)
        self.cycle(2 * 86400)  # only the seven days before now have their runs
        for days, rules in ((90, [{"id": "rl", "name": "强化学习", "prefixes": ["agent"]}]), (3, []), (90, [])):
            self.cfg.update({"retention_days": days, "projects": rules})
            snap = self.cycle(3600)
            hours = self.hours()
            self.assertEqual({hours[back] for back in range(-1, 7)}, {48.0}, days)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], self.now[0] - 3600 - 3 * 86400)
        daily = self.col.answers.value("usage", days=8)["daily"]  # and so are they told
        self.assertEqual([d["gpu_hours"] for d in daily[:-1]], [48.0] * 7)

    def test_a_run_nothing_is_heard_of(self):
        """It has left the list, and what became of it the platform does not say. It must not run for ever."""
        self.older_version()
        self.cycle()
        rec = self.sco.jobs.pop("pt-long0001")
        self.sco.fail["acp jobs describe"] = "500 Internal Server Error"
        for _ in range(30):
            self.cycle(30)
        self.cycle(3600)
        seen = (NOW - self.today) / 1800
        self.assertEqual(self.hours()[0], round(seen, 2))
        for _ in range(3):
            snap = self.cycle(3600)
        self.assertEqual((self.hours()[0], self.hours()[1]), (round(seen, 2), 48))
        self.assertEqual((snap["deltas"]["running_gpus_1h"], self.col.answers.value("usage", days=2)["totals"]["stopped"]),
                         (0, 1))
        # What the platform says later counts.
        self.sco.add(dict(rec, state="SUCCEEDED", complete_time=iso(NOW + 1200)))
        del self.sco.fail["acp jobs describe"]
        self.cycle(3600)
        self.assertAlmostEqual(self.hours()[0], seen + 2 / 3, 2)

    def test_a_clock_that_was_ahead(self):
        self.older_version()
        self.cycle(400 * 86400)
        self.assertGreater(self.store.kv_get("ws:coverage_from"), NOW)
        self.now[0] = NOW
        snap = self.cycle(60)
        self.assertEqual(snap["sources"]["jobs_recent"]["coverage_from"], NOW + 60 - 48 * 3600)
        self.assertLessEqual(self.store.kv_get("ws:watermark"), NOW + 60)
        self.assertEqual(self.store.kv_get("ws:synced_at"), NOW + 60)

    def test_what_is_older_than_the_runs_stays(self):
        self.older_version()
        self.store.upsert_usage([{"day": self.day(100), "project": "", "gpu_hours": 7.0}])
        self.cfg.update({"retention_days": 3})
        self.cycle()
        self.assertEqual(sorted(self.hours()), [0, 1, 2, 100])

    def test_without_an_account(self):
        self.cfg.update({"user_name": ""})
        self.cycle()
        self.assertEqual(self.store.usage_since("2000-01-01"), [])


class NowTests(CollectorTestCase):
    """The small comparisons and what needs attention."""

    def test_an_hour_ago(self):
        self.sco.add(raw_job("pt-run00001", "RUNNING", NOW - 7200, started=NOW - 7100, gpus=2))
        self.sco.add(raw_job("pt-run00002", "RUNNING", NOW - 7200, started=NOW - 60, gpus=4))
        self.sco.add(raw_job("pt-end00001", "SUCCEEDED", NOW - 40 * 3600, started=NOW - 38 * 3600, completed=NOW - 28 * 3600))
        self.store.add_gpu_point({"t": NOW - 3500, "util": 61.5, "gpus": 2})
        self.assertEqual(set(self.cycle(backfill="skip")["deltas"].values()), {None, 61.5})
        self.assertEqual(self.cycle()["deltas"], {"running_gpus_1h": 2, "queued_gpus_1h": 4, "gpu_hours_24h_prev": 10,
                                                  "util_1h": 61.5})

    def lose(self, n=6):
        for i in range(n):
            self.sco.add(raw_job("pt-lost000%d" % i, "FAILED", NOW - 9000, started=NOW - 8000, completed=NOW - 120 - i))

    def test_what_needs_attention(self):
        self.lose()
        found = self.cycle()["insights"]
        self.assertEqual((found[0]["kind"], found[0]["level"], found[0]["metric"]), ("wave", "critical", "−6"))

    def test_a_request_of_a_size_that_is_seldom_asked_for(self):
        """The pages mark it by the requests of two weeks, so the notice has to know of them as well."""
        for i in range(12):
            t = NOW - (5 + i % 5) * 86400
            rec = raw_job("pt-big%05d" % i, "SUCCEEDED", t, started=t + 60 * (20 + i), completed=t + 9000, gpus=8)
            self.store.upsert_jobs([model.normalize_job(rec, ME, t)], seen=t)
        self.store.kv_set("workspace", "demo-ws")
        self.sco.add(raw_job("pt-wait0001", "QUEUEING", NOW - 3 * 3600, gpus=8))
        snap = self.cycle()
        self.assertEqual([(x["title"], x["args"]["job"]) for x in snap["insights"] if x["kind"] == "overdue"],
                         [("有个请求等得太久", model.job_key(snap["jobs"][0]))])
        usual = self.col.answers.value("forecast")["jobs"][0]["usual"]
        self.assertEqual((usual["n"], usual["days"]), (13, 14))  # the one that waits is among them

    def test_a_rule_that_fails_costs_only_the_remarks(self):
        self.lose()
        with mock.patch.object(insights, "build", side_effect=ZeroDivisionError):
            snap = self.cycle()
        self.assertEqual((snap["insights"], len(snap["recent"])), ([], 6))

    def test_an_old_list_says_nothing_about_now(self):
        self.lose()
        self.cycle()
        self.sco.fail["acp jobs list"] = "500 Internal Server Error"
        for _ in range(3):
            snap = self.cycle(100)
        self.assertEqual([x["kind"] for x in snap["insights"]], ["stale", "wave", "stale"])
        for _ in range(4):
            snap = self.cycle(100)
        self.assertEqual([x["kind"] for x in snap["insights"]], ["stale", "stale"])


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

    def test_idle_gpus_become_an_alert_also_when_nobody_wants_to_be_told(self):
        self.cfg.update({"notify": {"gpu_idle": False}})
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

    def test_projects_have_the_figures_of_their_cards(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.sco.add(named(raw_job("pt-mine0002", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2), "rm-1"))
        self.cycle()
        self.col.gpu.run_round()
        snap = self.col.snapshot()  # made again when the round was over
        rows = {p["id"]: (p["sampled_gpus"], p["util"], p["low_gpus"], p["idle_gpus"]) for p in snap["projects"]}
        self.assertEqual(rows, {"exp": (2, 45, 1, 0), "rm": (2, 45, 1, 0)})
        self.assertEqual(snap["gpu"]["summary"]["gpus"], 4)
        self.assertEqual(len(self.store.gpu_samples_since(0)), 4)
        self.now[0] += 300
        self.col.gpu.run_round()
        self.assertEqual({p["idle_gpus"] for p in self.col.snapshot()["projects"]}, {1})

    def test_idle_cards_are_told_of(self):
        self.sco.add(raw_job("pt-mine0001", "RUNNING", NOW - 3600, started=NOW - 3000, gpus=2))
        self.cycle()
        for _ in range(3):
            self.col.gpu.run_round()
            self.now[0] += 300
        self.assertEqual(self.kinds().count("gpu_idle"), 1)
        self.assertEqual([title for title, _ in self.notifier.sent], ["有卡没在算"])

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
        # A stand-in path: the check must not depend on sco being installed on this machine.
        self.sco.executable = lambda: "/fake/sco"
        checks = {c["name"]: c for c in collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)}
        c = checks["显卡采样"]
        supported = collector_mod.tty_supported()
        if supported:
            self.assertTrue(c["ok"])
            self.assertEqual(c["detail"], "每 5 分钟读一轮，只在我自己的任务里运行 nvidia-smi。一轮最多 64 个任务，同时 3 个。")
        else:
            self.assertFalse(c["ok"])
            self.assertTrue(c["warn"])
        self.cfg.update({"gpu": {"enabled": False}})
        checks = {c["name"]: c for c in collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)}
        if supported:
            self.assertEqual(checks["显卡采样"]["detail"], "在设置里关掉了“读显卡”，别的页照常")
        self.assertEqual(self.sco.tty_calls, [])

    def test_doctor_says_whether_sco_is_signed_in(self):
        self.sco.executable = lambda: "/fake/sco"

        def look(error=None):
            self.sco.fail, self.sco.calls = {"acp jobs list": error} if error else {}, []
            checks = collector_mod.doctor_checks(self.cfg.get(), self.sco, self.tmp.name)
            return {c["name"]: c for c in checks}, [" ".join(c[:3]) for c in self.sco.calls]
        checks, calls = look()
        self.assertEqual([checks[name]["ok"] for name in ("sco 已登录", "工作空间可列任务", "CCI 容器可读")], [True] * 3)
        # Without the account nothing can be read. One line says so, and no other question is asked.
        checks, calls = look("401 Unauthorized")
        self.assertEqual(calls, ["version", "acp jobs list"])
        self.assertEqual((checks["sco 已登录"]["ok"], checks["sco 已登录"]["detail"]), (False, "auth：401 Unauthorized"))
        self.assertEqual(checks["sco 已登录"]["text"], "平台不认这个 AccessKey：401 Unauthorized")
        self.assertEqual(list(checks), ["找到 sco", "sco 版本", "sco 已登录", "显卡采样", "数据目录可写"])
        self.assertFalse(look("403 SignatureDoesNotMatch")[0]["sco 已登录"]["ok"])
        # The platform knows who asks and has no such workspace.
        checks, _ = look("404 Not Found")
        self.assertEqual([checks[name]["ok"] for name in ("sco 已登录", "工作空间可列任务")], [True, False])
        self.assertEqual([checks["工作空间可列任务"][k] for k in ("detail", "text")],
                         ["not_found：404 Not Found", "没有这个工作空间：404 Not Found"])
        # These do not tell.
        for error in ("403 Forbidden", "context deadline exceeded", "500 Internal Server Error"):
            checks, _ = look(error)
            self.assertNotIn("sco 已登录", checks)
            self.assertFalse(checks["工作空间可列任务"]["ok"])

    def test_doctor_without_sco_still_says_when_sampling_cannot_work_here(self):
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
