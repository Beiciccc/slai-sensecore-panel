import os
import sqlite3
import tempfile
import unittest

from _util import NOW

from scpanel.store import Store


def job(name, phase, updated, **kw):
    j = {"name": name, "phase": phase, "user": "L900000001", "cluster": "gpu-cluster-a", "quota": "SPOT",
         "created": NOW - 3600, "started": None, "completed": None, "suspended": None, "updated": updated,
         "gpus": 1}
    j.update(kw)
    return j


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "panel.db")
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_wal(self):
        # Closed right away: on Windows an open database file cannot be deleted afterwards.
        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        finally:
            db.close()

    def test_newer_update_wins(self):
        self.store.upsert_jobs([job("pt-a", "running", NOW - 100, started=NOW - 100)], seen=NOW)
        self.store.upsert_jobs([job("pt-a", "queued", NOW - 500)], seen=NOW)
        self.assertEqual(self.store.get_job("pt-a")["phase"], "running")
        self.store.upsert_jobs([job("pt-a", "succeeded", NOW, started=NOW - 100, completed=NOW)], seen=NOW)
        self.assertEqual(self.store.get_job("pt-a")["phase"], "succeeded")
        self.assertEqual(self.store.active_names(), {})

    def test_queries(self):
        self.store.upsert_jobs([
            job("pt-a", "running", NOW, started=NOW - 600),
            job("pt-b", "succeeded", NOW, created=NOW - 7200, started=NOW - 7000, completed=NOW - 60),
            job("pt-c", "failed", NOW, created=NOW - 90000, started=NOW - 89000, completed=NOW - 88000,
                user="L900000002"),
        ], seen=NOW)
        self.assertEqual(self.store.active_names(), {"pt-a": "L900000001"})
        self.assertEqual({j["name"] for j in self.store.active_jobs()}, {"pt-a"})
        self.assertEqual({j["name"] for j in self.store.jobs_in_window(NOW - 86400)}, {"pt-a", "pt-b"})
        self.assertEqual({j["name"] for j in self.store.jobs_started_since(NOW - 7200)}, {"pt-a", "pt-b"})
        self.assertEqual({j["name"] for j in self.store.jobs_created_since(NOW - 3600)}, {"pt-a"})
        self.assertEqual(self.store.count_jobs(), 3)

    def test_events_dedupe(self):
        a = self.store.add_event(NOW, "info", "job_running", "t", "b", "pt-a", "job_running:pt-a")
        self.assertIsNotNone(a)
        self.assertIsNone(self.store.add_event(NOW, "info", "job_running", "t", "b", "pt-a", "job_running:pt-a"))
        b = self.store.add_event(NOW + 1, "warn", "afs_high", "t2", "b2")
        c = self.store.add_event(NOW + 2, "warn", "afs_high", "t2", "b2")
        self.assertTrue(a < b < c)
        self.assertEqual([e["id"] for e in self.store.events_after(a)], [b, c])
        self.assertEqual([e["id"] for e in self.store.recent_events(2)], [c, b])
        self.assertEqual(self.store.last_event_id(), c)
        self.assertEqual(set(self.store.events_after(0)[0]), {"id", "t", "level", "kind", "title", "body", "job"})

    def test_history_kv_afs_prune(self):
        self.store.add_history({"t": NOW - 100, "ws": {}})
        self.store.add_history({"t": NOW, "ws": {}})
        self.assertEqual([p["t"] for p in self.store.history_since(NOW - 50)], [NOW])
        self.store.kv_set("x", {"a": 1})
        self.store.kv_set("x", {"a": 2})
        self.assertEqual(self.store.kv_get("x"), {"a": 2})
        self.assertEqual(self.store.kv_get("missing", 5), 5)
        self.store.add_afs_sample(NOW, 10, 20)
        self.assertEqual(self.store.afs_samples_since(NOW - 1), [(NOW, 10)])
        self.store.upsert_jobs([job("pt-old", "succeeded", NOW - 99999, created=NOW - 99999,
                                    completed=NOW - 99000),
                                job("pt-live", "running", NOW - 99999, created=NOW - 99999)], seen=NOW)
        self.store.prune(NOW - 50)
        self.assertEqual([p["t"] for p in self.store.history_since(0)], [NOW])
        self.assertIsNone(self.store.get_job("pt-old"))
        self.assertIsNotNone(self.store.get_job("pt-live"))

    def test_runs_with_the_same_name_are_kept_apart(self):
        first = job("my-sft-run", "succeeded", NOW - 3000, uid="a" * 32, created=NOW - 7200,
                    started=NOW - 7000, completed=NOW - 3000)
        second = job("my-sft-run", "running", NOW, uid="b" * 32, created=NOW - 600, started=NOW - 500)
        self.store.upsert_jobs([first], seen=NOW - 3000)
        self.store.upsert_jobs([second], seen=NOW)
        self.assertEqual(self.store.count_jobs(), 2)
        self.assertEqual(self.store.get_job("my-sft-run")["uid"], "b" * 32)
        self.assertEqual(self.store.active_names(), {"my-sft-run": "L900000001"})
        self.assertEqual(self.store.active_runs(), {"my-sft-run:" + "b" * 32: ("my-sft-run", "L900000001")})
        self.assertEqual({j["uid"] for j in self.store.jobs_in_window(NOW - 86400)}, {"a" * 32, "b" * 32})
        got, seen = self.store.get_run("my-sft-run:" + "a" * 32)
        self.assertEqual((got["phase"], seen), ("succeeded", NOW - 3000))
        self.assertIsNone(self.store.get_run("my-sft-run:nope"))

    def test_clear_afs_samples(self):
        self.store.add_afs_sample(NOW - 60, 10, 20)
        self.store.add_afs_sample(NOW, 11, 20)
        self.store.clear_afs_samples()
        self.assertEqual(self.store.afs_samples_since(0), [])

    def test_migrates_name_keyed_jobs_table(self):
        self.store.close()
        os.remove(self.path)
        old = sqlite3.connect(self.path)
        old.executescript("""
            CREATE TABLE jobs (name TEXT PRIMARY KEY, user TEXT, cluster TEXT, quota TEXT, phase TEXT,
                created REAL, started REAL, ended REAL, updated REAL, seen REAL,
                active INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL);
            CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE history (t REAL NOT NULL, data TEXT NOT NULL);
            INSERT INTO jobs (name, active, data) VALUES ('pt-a', 1, '{"name": "pt-a"}');
            INSERT INTO kv VALUES ('ws:watermark', '1'), ('ws:backfill_done', '{"t": 1}'), ('workspace', '"demo-ws"');
            INSERT INTO history VALUES (1, '{"t": 1}');
        """)
        old.commit()
        old.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.count_jobs(), 0)
        self.assertIsNone(self.store.kv_get("ws:watermark"))
        self.assertIsNone(self.store.kv_get("ws:backfill_done"))
        self.assertEqual(self.store.kv_get("workspace"), "demo-ws")
        self.assertEqual(len(self.store.history_since(0)), 1)
        self.store.upsert_jobs([job("pt-a", "running", NOW, uid="c" * 32)], seen=NOW)
        self.store.close()
        self.store = Store(self.path)  # a current database is left alone
        self.assertEqual(self.store.count_jobs(), 1)

    def test_reset_workspace_data(self):
        self.store.upsert_jobs([job("pt-a", "running", NOW)], seen=NOW)
        self.store.kv_set("ws:watermark", NOW)
        self.store.kv_set("workspace", "demo-ws")
        self.store.add_event(NOW, "info", "x", "t")
        self.store.reset_workspace_data()
        self.assertEqual(self.store.count_jobs(), 0)
        self.assertIsNone(self.store.kv_get("ws:watermark"))
        self.assertEqual(self.store.kv_get("workspace"), "demo-ws")
        self.assertEqual(len(self.store.recent_events()), 1)



class GpuStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "panel.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_latest_record_per_node(self):
        self.store.add_gpu_nodes(NOW - 600, [{"key": "a|w0", "v": 1}, {"key": "b|w0", "v": 1}])
        self.store.add_gpu_nodes(NOW, [{"key": "a|w0", "v": 2}])
        latest = {r["key"]: r["v"] for r in self.store.latest_gpu_nodes(NOW - 3600)}
        self.assertEqual(latest, {"a|w0": 2, "b|w0": 1})
        self.assertEqual({r["key"] for r in self.store.latest_gpu_nodes(NOW - 60)}, {"a|w0"})
        self.store.add_gpu_nodes(NOW, [])

    def test_prune_keeps_details_shorter(self):
        self.store.add_gpu_point({"t": NOW - 7 * 3600, "util": 50.0})
        self.store.add_gpu_point({"t": NOW, "util": 60.0})
        self.store.add_gpu_nodes(NOW - 7 * 3600, [{"key": "a|w0"}])
        self.store.add_gpu_nodes(NOW, [{"key": "b|w0"}])
        self.store.prune(NOW - 14 * 86400, detail_cutoff=NOW - 6 * 3600)
        self.assertEqual(len(self.store.gpu_history_since(0)), 2)
        self.assertEqual([r["key"] for r in self.store.latest_gpu_nodes(0)], ["b|w0"])
        self.store.prune(NOW - 3600)
        self.assertEqual([p["util"] for p in self.store.gpu_history_since(0)], [60.0])

    def test_reset_and_schema_version(self):
        self.store.add_gpu_point({"t": NOW, "util": 1.0})
        self.store.add_gpu_nodes(NOW, [{"key": "a|w0"}])
        self.store.kv_set("ws:gpu_round_at", NOW)
        self.store.reset_workspace_data()
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertEqual(self.store.latest_gpu_nodes(0), [])
        self.assertIsNone(self.store.kv_get("ws:gpu_round_at"))
        db = sqlite3.connect(self.store.path)
        try:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
        finally:
            db.close()

    def test_aoss_samples(self):
        self.store.add_aoss_sample(NOW - 3600, "demo-bucket", 100, 2, False)
        self.store.add_aoss_sample(NOW, "demo-bucket", 120, 3, True)
        self.store.add_aoss_sample(NOW, "demo-bucket/a/", 5, 1, False)
        rows = self.store.aoss_samples_since(0, "demo-bucket")
        self.assertEqual([(r["bytes"], r["objects"], r["truncated"]) for r in rows], [(100, 2, False), (120, 3, True)])
        self.assertEqual(len(self.store.aoss_samples_since(NOW - 10)), 2)
        self.store.prune(NOW - 60)
        self.assertEqual(len(self.store.aoss_samples_since(0)), 2)
        # Not tied to a workspace: switching workspaces keeps the bucket history.
        self.store.reset_workspace_data()
        self.assertEqual(len(self.store.aoss_samples_since(0)), 2)

    def test_reset_gpu_data_keeps_everything_else(self):
        self.store.add_gpu_point({"t": NOW, "util": 1.0})
        self.store.add_gpu_nodes(NOW, [{"key": "a|w0"}])
        self.store.add_history({"t": NOW, "ws": {}, "mine": {}, "c": {}})
        for k in ("ws:gpu_round_at", "ws:gpu_round", "ws:watermark", "workspace"):
            self.store.kv_set(k, NOW)
        self.store.reset_gpu_data()
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertEqual(self.store.latest_gpu_nodes(0), [])
        self.assertIsNone(self.store.kv_get("ws:gpu_round_at"))
        self.assertIsNone(self.store.kv_get("ws:gpu_round"))
        self.assertEqual(self.store.kv_get("ws:watermark"), NOW)
        self.assertEqual(self.store.kv_get("workspace"), NOW)
        self.assertEqual(len(self.store.history_since(0)), 1)


if __name__ == "__main__":
    unittest.main()
