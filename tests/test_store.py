import datetime
import json
import os
import random
import sqlite3
import tempfile
import unittest
from unittest import mock

from _util import NOW, full_disk

from scpanel import store as store_mod
from scpanel.model import ACTIVE_PHASES, end_time, job_key
from scpanel.pool import MAX_AGE, READING, history_answer
from scpanel.store import USAGE_FIELDS, Run, Store

HOUR, DAY = 3600.0, 86400.0

# How version 0.4.0 (schema 4) made its tables and wrote a job, word for word.
V4_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    user TEXT, cluster TEXT, quota TEXT, phase TEXT,
    created REAL, started REAL, ended REAL, updated REAL, seen REAL,
    active INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_name ON jobs(name);
CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created);
CREATE INDEX IF NOT EXISTS jobs_started ON jobs(started);
CREATE INDEX IF NOT EXISTS jobs_ended ON jobs(ended);
CREATE INDEX IF NOT EXISTS jobs_active ON jobs(active);
CREATE TABLE IF NOT EXISTS history (t REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history_t ON history(t);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    t REAL NOT NULL, level TEXT, kind TEXT, title TEXT, body TEXT, job TEXT,
    dedupe TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS events_t ON events(t);
CREATE TABLE IF NOT EXISTS afs_samples (t REAL NOT NULL, used_bytes INTEGER, quota_bytes INTEGER);
CREATE INDEX IF NOT EXISTS afs_samples_t ON afs_samples(t);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS gpu_history (t REAL NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS gpu_history_t ON gpu_history(t);
CREATE TABLE IF NOT EXISTS gpu_nodes (t REAL NOT NULL, node TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS gpu_nodes_t ON gpu_nodes(t);
CREATE INDEX IF NOT EXISTS gpu_nodes_node ON gpu_nodes(node, t);
CREATE TABLE IF NOT EXISTS aoss_samples (
    t REAL NOT NULL, bucket TEXT NOT NULL, bytes INTEGER, objects INTEGER,
    truncated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS aoss_samples_bucket ON aoss_samples(bucket, t);
"""
V4_UPSERT = """
INSERT INTO jobs (key, name, user, cluster, quota, phase, created, started, ended, updated, seen, active, data)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(key) DO UPDATE SET
    name=excluded.name, user=excluded.user, cluster=excluded.cluster, quota=excluded.quota, phase=excluded.phase,
    created=excluded.created, started=excluded.started, ended=excluded.ended,
    updated=excluded.updated, seen=excluded.seen, active=excluded.active, data=excluded.data
WHERE excluded.updated IS NULL OR jobs.updated IS NULL OR excluded.updated >= jobs.updated
"""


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
        for since, limit, names in ((NOW - 7200, 9, ["pt-b"]), (NOW - 7199, 9, []), (0, 9, ["pt-b", "pt-c"]),
                                    (0, 1, ["pt-b"])):
            self.assertEqual([j["name"] for j in self.store.jobs_over_since(since, limit)], names)
        self.assertEqual(self.store.count_jobs(), 3)

    def test_lists_of_runs_are_read_in_their_order(self):
        """From the index of the time they are sorted by. To look up all that are over and sort them takes ten
        times as long, for every page of an export again."""
        asked, fetch = [], self.store._fetch
        with mock.patch.object(self.store, "_fetch", lambda sql, args=(): asked.append((sql, args)) or fetch(sql, args)):
            self.store.ended_since(NOW)
            self.store.ended_since(NOW, (NOW + 5, "pt-a:"))
            self.store.jobs_over_since(NOW, 100)
        plans = [" ".join(r[3] for r in self.store._rows("EXPLAIN QUERY PLAN " + sql, args)) for sql, args in asked]
        self.assertEqual(["jobs_ended" in plan for plan in plans], [True, True, False])
        self.assertIn("jobs_created", plans[2])
        self.assertFalse(any("jobs_active" in plan for plan in plans), plans)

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

    def test_events_of_a_job(self):
        for name, title in (("pt-demo0001", "一"), ("pt-demo0002", "二"), (None, "三"), ("pt-demo0001", "四")):
            self.store.add_event(NOW, "info", "job_running", title, job=name)
        self.assertEqual([(e["title"], e["job"]) for e in self.store.job_events("pt-demo0001")],
                         [("一", "pt-demo0001"), ("四", "pt-demo0001")])
        self.assertEqual(self.store.job_events("pt-demo"), [])
        plan = self.store._rows("EXPLAIN QUERY PLAN SELECT * FROM events WHERE job = 'x' ORDER BY id")
        self.assertIn("events_job", "".join(r["detail"] for r in plan))  # not the whole table

    def test_was_it_told(self):
        for i, dedupe in enumerate(("gpu_idle:pt-a:u|w0:100", "gpu_idle:pt-ab:u|w0:200", None)):
            self.store.add_event(NOW + i, "warn", "gpu_idle", "t", dedupe=dedupe)
        for name, told in (("gpu_idle:pt-a:u|w0:", True), ("gpu_idle:pt-a:u|w0:100", True), ("gpu_idle:pt-ab:", True),
                           ("gpu_idle:pt-a:u|w1:", False), ("gpu_idle:pt-a:u|w0:1000", False), ("job_failed:", False)):
            self.assertEqual(self.store.was_told(name), told, name)

    def test_events_before_one(self):
        ids = [self.store.add_event(NOW + i, "info", "job_running", str(i)) for i in range(5)]
        self.assertEqual([e["id"] for e in self.store.events_before(ids[3], 2)], [ids[2], ids[1]])
        self.assertEqual([e["id"] for e in self.store.events_before(ids[2], 9)], [ids[1], ids[0]])
        self.assertEqual(self.store.events_before(ids[0]), [])
        self.assertEqual(self.store.events_before(2 ** 62, 1), self.store.recent_events(1))

    def test_history_in_steps(self):
        times = [NOW - 86400 + 30 * i for i in range(2880)] + [NOW - 86400 * 9]
        for t in random.Random(1).sample(times, len(times)):
            self.store.add_history({"t": t, "ws": {}})
        for since, step in ((NOW - 86400, 86400 / 599), (NOW - 3600, 3600 / 599), (0, 7.3 * 86400), (NOW - 600, 60), (NOW, 9)):
            newest = {}
            for t in sorted(t for t in times if t >= since):
                newest[int(t / step)] = t
            got = [p["t"] for p in self.store.history_steps(since, step)]
            self.assertEqual(got, sorted(newest.values()), step)
        self.assertLessEqual(len(self.store.history_steps(NOW - 86400, 86400 / 599)), 600)
        self.assertEqual(self.store.history_steps(NOW + 1, 60), [])
        # Two of them at one moment count as one.
        self.store.add_history({"t": NOW - 30, "ws": {}})
        self.assertEqual(len(self.store.history_steps(NOW - 60, 1)), 2)

    def test_runs_that_ended_page_by_page(self):
        ended = [NOW - 60 * (i // 3) for i in range(40)]  # several at one moment
        self.store.upsert_jobs([job("pt-%02d" % i, "succeeded", NOW, completed=t) for i, t in enumerate(ended)]
                               + [job("pt-live", "running", NOW), job("pt-old", "failed", NOW, completed=NOW - 3601)])
        whole, last = [], None
        while True:
            page = self.store.ended_since(NOW - 3600, last, 7)
            self.assertLessEqual(len(page), 7)
            if not page:
                break
            whole, last = whole + page, page[-1][:2]
        self.assertEqual([(t, j["name"]) for t, _, j in whole],
                         sorted(((t, "pt-%02d" % i) for i, t in enumerate(ended)), reverse=True))
        self.assertEqual([key for _, key, _ in whole], [job_key(j) for _, _, j in whole])
        with self.store._writing() as db:
            db.execute("UPDATE jobs SET data = '{' WHERE name = 'pt-00'")
        self.assertEqual([j for _, _, j in self.store.ended_since(NOW - 1)].count(None), 1)

    def test_runs_by_name(self):
        self.store.upsert_jobs([job("pt-%03d" % i, "running", NOW, uid="a") for i in range(700)] + [
            job("pt-001", "failed", NOW, uid="b", completed=NOW), job("pt-002", "failed", NOW, uid="b", user="L900000002")])
        got = self.store.runs_named({"pt-%03d" % i for i in range(650)} | {"pt-nope"}, "L900000001")
        self.assertEqual(sorted(r.key for r in got), sorted(["pt-%03d:a" % i for i in range(650)] + ["pt-001:b"]))
        self.assertEqual(self.store.runs_named((), "L900000001"), [])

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

    def test_prune_notes_down_which_days_are_gone(self):
        self.store.prune(NOW - 9 * DAY)
        self.assertIsNone(self.store.kv_get("ws:coverage_from"))  # nothing was known yet
        self.store.kv_set("ws:coverage_from", NOW - 30 * DAY)
        self.store.prune(NOW - 9 * DAY)
        self.assertEqual(self.store.kv_get("ws:coverage_from"), NOW - 9 * DAY)
        self.store.prune(NOW - 60 * DAY)  # the runs are to be kept longer: that brings none of them back
        self.assertEqual(self.store.kv_get("ws:coverage_from"), NOW - 9 * DAY)

    def writers(self):
        """Everything that writes, as it is called."""
        s, sample = self.store, ("n", 0, "k", 1, 1, 1, 1)
        point = {"t": NOW, "util": 1.0}
        return [
            lambda: s.upsert_jobs([job("pt-a", "running", NOW)], seen=NOW), lambda: s.add_history(point),
            lambda: s.add_event(NOW, "info", "x", "t"), lambda: s.add_afs_sample(NOW, 1, 2), s.clear_afs_samples,
            lambda: s.add_aoss_sample(NOW, "demo-bucket", 1, 1, False), lambda: s.kv_set("x", 1),
            lambda: s.add_gpu_round(NOW, [{"key": "n"}], point, [sample], {}), lambda: s.add_gpu_point(point),
            lambda: s.add_gpu_nodes(NOW, [{"key": "n"}]), lambda: s.add_gpu_samples(NOW, [sample]),
            lambda: s.upsert_usage([{"day": "2026-12-07", "project": ""}]), lambda: s.prune(NOW), s.reset_gpu_data,
            s.reset_workspace_data]

    def test_a_write_that_fails_leaves_nothing_behind(self):
        other = sqlite3.connect(self.path, timeout=.1)
        try:  # closed before the folder goes: on Windows an open file stays
            for write in self.writers():
                with full_disk(self.store):
                    self.assertRaises(sqlite3.OperationalError, write)
                other.execute("BEGIN IMMEDIATE")  # another copy of the panel can write
                other.rollback()
        finally:
            other.close()
        self.assertEqual((self.store.count_jobs(), self.store.last_event_id(), self.store.kv_get("x")), (0, 0, None))
        for write in self.writers():
            write()

    def test_a_job_that_cannot_be_stored(self):
        with self.assertRaises(sqlite3.Error):
            self.store.upsert_jobs([job("pt-a", "running", NOW), job("pt-b", "running", NOW, user={"a": 1})])
        self.assertFalse(self.store._db.in_transaction)
        self.assertEqual(self.store.count_jobs(), 0)
        # 0.4.0 kept such numbers, and a run it knew comes back here when it is over.
        self.store.upsert_jobs([job("pt-c", "deleted", NOW, gpus=10 ** 19, nodes="many", mig=None)], seen=NOW)
        self.assertEqual([(r.gpus, r.nodes, r.mig) for r in self.store.runs_since(0)], [(0, 0, 0)])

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


class UpgradeTests(unittest.TestCase):
    """Opening a database that version 0.4.0 left behind."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "panel.db")

    def open(self):
        store = Store(self.path)
        self.addCleanup(store.close)  # runs before the folder is removed; closing twice is fine
        return store

    def old_panel(self, jobs=(), more=None):
        """What 0.4.0 does when it starts and then stores ``jobs``."""
        db = sqlite3.connect(self.path)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(V4_SCHEMA)
            db.execute("PRAGMA user_version=4")
            for j in jobs:
                active = 1 if j["phase"] in ACTIVE_PHASES else 0
                db.execute(V4_UPSERT, (
                    job_key(j), j["name"], j["user"], j["cluster"], j["quota"], j["phase"], j["created"], j["started"],
                    None if active else end_time(j), j["updated"], NOW, active,
                    json.dumps(j, ensure_ascii=False, sort_keys=True)))
            if more:
                more(db)
            db.commit()
        finally:
            db.close()

    def dump(self, *tables):
        """Every row of the tables of 0.4.0 (or of ``tables``), with its rowid."""
        db = sqlite3.connect(self.path)
        try:
            out = {}
            for t in tables or ("jobs", "history", "events", "afs_samples", "kv", "gpu_history", "gpu_nodes",
                                "aoss_samples", "sqlite_sequence"):
                cur = db.execute("SELECT rowid AS id_, * FROM %s ORDER BY rowid" % t)
                names = [c[0] for c in cur.description]
                out[t] = [dict(zip(names, row)) for row in cur]
            return out
        finally:
            db.close()

    def pragma(self, text):
        db = sqlite3.connect(self.path)
        try:
            return db.execute("PRAGMA " + text).fetchall()
        finally:
            db.close()

    JOBS = [
        job("pt-demo0001", "running", NOW, uid="u1", display_name="agent-grpo-1", cluster_display="gpu_cluster_a",
            gpus=8, mig=0, nodes=2, started=NOW - 3000),
        job("pt-demo0002", "queued", NOW, uid="u2", display_name="eval-数学-2", cluster_display="", gpus=1, mig=0,
            nodes=1),
        job("pt-demo0003", "failed", NOW - 60, uid="u3", display_name="", cluster_display="gpu_cluster_a", gpus=0,
            mig=2, nodes=1, started=NOW - 3000, completed=NOW - 90, user="L900000002"),
        # The same name again, and a record of a very old panel that lacks what came later.
        job("my-sft-run", "succeeded", NOW - 9000, uid="a" * 32, display_name="my-sft-run", started=NOW - 9900,
            created=NOW - 9950, completed=NOW - 9000),
        job("my-sft-run", "deleted", NOW - 50, uid="", quota="RESERVED"),
    ]

    def test_version_5_as_it_was_at_first(self):
        """Without the table and the columns that came while 1.0 was made. Its days are kept, and what was not
        counted on them is not known."""
        store = self.open()
        store.upsert_jobs(self.JOBS, seen=NOW)
        store.close()
        db = sqlite3.connect(self.path)
        try:
            db.executescript("""
                DROP TABLE pool_spans; DROP INDEX events_job; DROP TABLE usage_daily;
                CREATE TABLE usage_daily (
                    day TEXT NOT NULL, project TEXT NOT NULL, name TEXT, gpu_hours REAL, spot_hours REAL,
                    reserved_hours REAL, util_hours REAL, runs INTEGER, finished INTEGER, failed INTEGER,
                    reclaimed INTEGER, peak_gpus INTEGER, PRIMARY KEY(day, project));
                INSERT INTO usage_daily VALUES ('2026-12-20', 'agent', 'Agent RL', 10, 9, 1, 8, 7, 4, 2, 1, 6);""")
        finally:
            db.close()
        self.assertEqual(self.pragma("user_version"), [(5,)])
        store = self.open()
        day = {"day": "2026-12-20", "project": "agent", "name": "Agent RL", "gpu_hours": 10.0, "spot_hours": 9.0,
               "reserved_hours": 1.0, "util_hours": 8.0, "runs": 7, "finished": 4, "failed": 2, "never_started": None,
               "reclaimed": 1, "stopped": None, "peak_gpus": 6}
        self.assertEqual(store.usage_since(""), [day])
        store.upsert_usage([dict(day, never_started=1, stopped=0)])
        self.assertEqual(store.usage_since(""), [dict(day, never_started=1, stopped=0)])
        store.note_lending({"jobs": {"pt-demo0001": {"owner": "a", "serving": "b", "since": None}}, "standard": None}, NOW)
        self.assertEqual({s.job for s in store.lending_since(0)[1]}, {"", "pt-demo0001"})
        self.assertIn("events_job", {r[1] for r in self.pragma("index_list(events)")})
        self.assertEqual(len(store.runs_since(0)), len(self.JOBS))

    @staticmethod
    def fill_the_rest(db):
        db.execute("INSERT INTO history (t, data) VALUES (?, ?)", (NOW, '{"t":1,"ws":{}}'))
        db.executemany("INSERT INTO events (t, level, kind, title, body, job, dedupe) VALUES (?,?,?,?,?,?,?)",
                       [(NOW + i, "info", "job_running", "开始运行", "b", "pt-demo0001", "k%d" % i) for i in range(3)])
        db.execute("DELETE FROM events WHERE id = 3")  # ids are not used twice, also after the upgrade
        db.execute("INSERT INTO afs_samples VALUES (?, 10, 20)", (NOW,))
        db.executemany("INSERT INTO kv VALUES (?, ?)", [("workspace", '"demo-ws"'), ("ws:watermark", str(NOW))])
        db.execute("INSERT INTO gpu_history VALUES (?, ?)", (NOW, '{"t":1,"util":50.0}'))
        db.execute("INSERT INTO gpu_nodes VALUES (?, 'a|w0', ?)", (NOW, '{"key":"a|w0"}'))
        db.execute("INSERT INTO aoss_samples VALUES (?, 'demo-bucket', 5, 1, 0)", (NOW,))

    def test_every_row_is_kept(self):
        many = [job("pt-many%04d" % i, "succeeded", NOW - i, uid="m%d" % i, display_name="rm-%d" % i, gpus=i % 9,
                    cluster_display="gpu_cluster_b", mig=0, nodes=1, completed=NOW - i) for i in range(2100)]
        self.old_panel(self.JOBS + many, self.fill_the_rest)
        before = self.dump()
        self.assertEqual((len(before["jobs"]), self.pragma("user_version")), (2105, [(4,)]))
        store = self.open()
        after = self.dump()
        by_key = {job_key(j): j for j in self.JOBS + many}
        for row in after["jobs"]:
            j = by_key[row["key"]]
            self.assertEqual([row.pop(c) for c in ("display_name", "uid", "cluster_display", "gpus", "mig", "nodes")],
                             [j.get("display_name", ""), j["uid"], j.get("cluster_display", ""), j["gpus"],
                              j.get("mig", 0), j.get("nodes", 0)])
        self.assertEqual(after, before)
        self.assertEqual((self.pragma("user_version"), self.pragma("integrity_check")), ([(5,)], [("ok",)]))
        self.assertEqual(self.dump("gpu_cards", "usage_daily"), {"gpu_cards": [], "usage_daily": []})
        self.assertEqual(store.gpu_samples_since(0), [])
        self.assertEqual(store.add_event(NOW, "info", "x", "t"), 4)
        # Same content as when the new panel had stored the jobs itself.
        upgraded = store.runs_since(0)
        store.close()
        os.remove(self.path)
        store = self.open()
        store.upsert_jobs(self.JOBS + many, seen=NOW)
        self.assertEqual(store.runs_since(0), upgraded)

    def test_the_tables_are_those_of_a_new_database(self):
        self.old_panel(self.JOBS)
        self.open()

        def shape():
            db = sqlite3.connect(self.path)
            try:
                names = db.execute("SELECT type, name FROM sqlite_master ORDER BY name").fetchall()
                return {n: db.execute("PRAGMA %s(%s)" % ("table_info" if t == "table" else "index_info", n)).fetchall()
                        for t, n in names}
            finally:
                db.close()
        upgraded, self.path = shape(), os.path.join(self.tmp.name, "new.db")
        self.open()
        self.assertEqual(upgraded, shape())

    def test_older_versions_get_the_missing_tables(self):
        self.old_panel(self.JOBS, lambda db: db.executescript(
            "DROP TABLE gpu_history; DROP TABLE gpu_nodes; DROP TABLE aoss_samples; PRAGMA user_version=2"))
        store = self.open()
        self.assertEqual(len(store.runs_since(0)), len(self.JOBS))
        store.add_aoss_sample(NOW, "demo-bucket", 1, 1, False)
        store.add_gpu_point({"t": NOW, "util": 1.0})
        self.assertEqual((len(store.aoss_samples_since(0)), len(store.gpu_history_since(0))), (1, 1))

    def test_a_broken_row_does_not_stop_it(self):
        self.old_panel(self.JOBS, lambda db: db.executemany(
            "UPDATE jobs SET data = ? WHERE name = ?", [('{"gpus": ', "pt-demo0001"), ("[]", "pt-demo0002")]))
        store = self.open()
        runs = {r.name: (r.uid, r.gpus, r.mig, r.phase) for r in store.runs_since(0)}
        self.assertEqual(runs["pt-demo0001"], ("", 0, 0, "running"))
        self.assertEqual(runs["pt-demo0002"], ("", 0, 0, "queued"))
        self.assertEqual(runs["pt-demo0003"], ("u3", 0, 2, "failed"))
        # Nor does it later on.
        self.assertEqual(sorted(j["name"] for j in store.jobs_in_window(0)), ["my-sft-run"] * 2 + ["pt-demo0003"])
        self.assertIsNone(store.get_run("pt-demo0001:u1"))

    def test_a_row_with_odd_values_does_not_stop_it(self):
        """The first is what 0.4.0 wrote for a job that asked for that many."""
        def change(**kw):
            return json.dumps(dict(self.JOBS[1], **kw))
        for data, gpus in ((change(gpus=10 ** 19), 0), (change(gpus=float("inf")), 0), (change(gpus=float("nan")), 0),
                           (change(gpus="many"), 0), (change(display_name={"a": 1}), 1), (change(mig=[1]), 1),
                           (change(display_name="x\ud800"), 1), ("[" * 100000, 0), ("5", 0), (b"\xff\x00", 0)):
            self.old_panel(self.JOBS, lambda db: db.execute("UPDATE jobs SET data = ? WHERE name = 'pt-demo0002'", (data,)))
            store = Store(self.path)
            try:
                self.assertEqual({r.name: r.gpus for r in store.runs_since(0)}["pt-demo0002"], gpus, data[:80])
                json.dumps(store.jobs_in_window(0), allow_nan=False)
            finally:
                store.close()
            os.remove(self.path)

    def test_the_days_that_were_pruned_before(self):
        """0.4.0 kept 14 days, then it was told to keep 90: the runs of the days between are gone."""
        def since(value, *points):
            self.old_panel(self.JOBS, lambda db: (
                db.execute("INSERT INTO kv VALUES ('ws:coverage_from', ?)", (json.dumps(value),)),
                db.executemany("INSERT INTO history (t, data) VALUES (?, '{}')", [(t,) for t in points])))
            store = Store(self.path)
            try:
                return store.kv_get("ws:coverage_from")
            finally:
                store.close()
                os.remove(self.path)
        self.assertEqual(since(NOW - 40 * DAY, NOW - 14 * DAY, NOW), NOW - 14 * DAY)
        self.assertEqual(since(NOW - 40 * DAY), NOW - 9000)  # the oldest run that is over
        self.assertEqual(since(NOW - 40 * DAY, NOW), NOW - 9000)
        self.assertEqual(since(NOW - 2 * DAY, NOW - 14 * DAY), NOW - 2 * DAY)
        self.assertIsNone(since(None, NOW - 14 * DAY))

    def test_a_failed_upgrade_changes_nothing(self):
        self.old_panel(self.JOBS, self.fill_the_rest)
        before, columns = self.dump(), self.pragma("table_info(jobs)")
        fill = Store._fill_run_columns

        def full_disk(store):
            fill(store)
            raise sqlite3.OperationalError("database or disk is full")
        with mock.patch.object(Store, "_fill_run_columns", full_disk):
            self.assertRaises(sqlite3.OperationalError, Store, self.path)
        self.assertEqual((self.dump(), self.pragma("table_info(jobs)"), self.pragma("user_version")),
                         (before, columns, [(4,)]))
        self.assertEqual(len(self.open().runs_since(0)), len(self.JOBS))  # and the next start succeeds

    def test_an_older_panel_can_use_the_database_again(self):
        store = self.open()
        store.upsert_jobs(self.JOBS[:2], seen=NOW)
        # 0.4.0 opens it, sets the version back, and writes rows that lack the new columns.
        renamed = dict(self.JOBS[1], display_name="agent-eval-2", phase="running", started=NOW, updated=NOW + 5)
        self.old_panel(self.JOBS[2:] + [renamed])
        self.assertEqual(self.pragma("user_version"), [(4,)])
        by_name = {r.name: r for r in store.runs_since(0)}  # the panel that was open all the time
        self.assertEqual(len(by_name), 4)
        run = by_name["pt-demo0003"]
        self.assertEqual((run.uid, run.cluster_display, run.mig), ("u3", "gpu_cluster_a", 2))
        self.assertEqual(by_name["pt-demo0002"].phase, "running")
        store.close()
        runs = self.open().runs_since(0)
        self.assertEqual({r.key: r.display_name for r in runs if r.name.startswith("pt-")},
                         {"pt-demo0001:u1": "agent-grpo-1", "pt-demo0002:u2": "agent-eval-2", "pt-demo0003:u3": ""})
        self.assertEqual(self.pragma("user_version"), [(5,)])
        self.assertEqual([r["gpus"] for r in self.dump("jobs")["jobs"]], [8, 1, 0, 1, 1])


class RunTests(unittest.TestCase):
    """runs_since: the columns the statistics need, without parsing JSON."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.tmp.name, "panel.db"))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def names(self, since, **kw):
        return [r.name for r in self.store.runs_since(since, **kw)]

    def test_every_column(self):
        self.store.upsert_jobs([job(
            "pt-demo0001", "failed", NOW - 10, uid="u1", display_name="评测-1", cluster_display="gpu_cluster_a", gpus=8,
            mig=2, nodes=4, created=NOW - 900.5, started=NOW - 600.25, completed=NOW - 20)], seen=NOW)
        run, = self.store.runs_since(0)
        self.assertIsInstance(run, Run)
        self.assertEqual(run._asdict(), {
            "key": "pt-demo0001:u1", "name": "pt-demo0001", "uid": "u1", "display_name": "评测-1", "user": "L900000001",
            "cluster": "gpu-cluster-a", "cluster_display": "gpu_cluster_a", "quota": "SPOT", "gpus": 8, "mig": 2,
            "nodes": 4, "created": NOW - 900.5, "started": NOW - 600.25, "ended": NOW - 20, "phase": "failed"})

    def test_reads_no_json(self):
        self.store.upsert_jobs([job("pt-%d" % i, "succeeded", NOW, completed=NOW) for i in range(5)], seen=NOW)
        with mock.patch.object(store_mod.json, "loads", side_effect=AssertionError("parsed")):
            self.assertEqual(len(self.store.runs_since(0)), 5)

    def test_window(self):
        t = NOW - DAY
        self.store.upsert_jobs([
            job("ended-before", "succeeded", NOW, created=t - 90, started=t - 60, completed=t - 1),
            job("ended-at", "succeeded", NOW, created=t - 80, started=t - 50, completed=t),
            job("started-at", "failed", NOW, created=t - 70, started=t, completed=t + 5),
            job("created-at", "stopped", NOW, created=t, suspended=t + 9),
            job("old-and-running", "running", NOW, created=t - 9 * DAY, started=t - 8 * DAY),
            job("old-and-queued", "queued", NOW, created=t - 7 * DAY),
        ], seen=NOW)
        old = ["old-and-running", "old-and-queued"]
        # Oldest first; the active ones whatever their age.
        self.assertEqual(self.names(t), old + ["ended-at", "started-at", "created-at"])
        self.assertEqual(self.names(t, active=False), ["ended-at", "started-at", "created-at"])
        self.assertEqual(self.names(t + 10), old)
        self.assertEqual(self.names(t + 10, active=False), [])
        self.assertEqual(self.names(t - 1)[-4:], ["ended-before", "ended-at", "started-at", "created-at"])
        by_name = {r.name: r for r in self.store.runs_since(0)}
        self.assertEqual([by_name[n].ended for n in old], [None, None])
        self.assertEqual((by_name["created-at"].ended, by_name["created-at"].started), (t + 9, None))

    def test_one_user(self):
        self.store.upsert_jobs([job("a", "running", NOW), job("b", "running", NOW, user="L900000002"),
                                job("c", "succeeded", NOW, completed=NOW)], seen=NOW)
        self.assertEqual(self.names(0, user="L900000001"), ["a", "c"])
        self.assertEqual(self.names(0, user="L900000002"), ["b"])
        self.assertEqual(self.names(0, user=""), [])

    def test_a_run_that_is_over_always_has_an_end(self):
        # When the platform gives no time for it, it is the last one known: never "still running".
        self.store.upsert_jobs([job("a", "stopped", NOW - 5, started=NOW - 600),
                                job("b", "unknown", None, started=NOW - 600), job("c", "unknown", None)], seen=NOW)
        self.assertEqual([(r.name, r.ended) for r in self.store.runs_since(NOW - DAY)],
                         [("a", NOW - 5), ("b", NOW - 600), ("c", NOW - 3600)])
        self.assertEqual((self.names(NOW - 3600), self.names(NOW - 3599)), (["a", "b", "c"], ["a", "b"]))

    def test_the_same_as_the_database_says(self):
        """Whatever was asked for before, and in whatever order."""
        rng = random.Random(4)
        phases = ("queued", "starting", "running", "succeeded", "failed", "stopped", "unknown")
        jobs = []
        for i in range(400):
            t = [NOW - rng.random() * 5 * DAY for _ in range(3)]
            t = [rng.choice((x, float(int(x)))) for x in sorted(t)]
            jobs.append(job("pt-%d" % i, rng.choice(phases), NOW, user="L90000000%d" % rng.randint(1, 3),
                            **{k: x if rng.random() < .8 else None for k, x in zip(("created", "started", "completed"), t)}))
        self.store.upsert_jobs(jobs, seen=NOW)
        for _ in range(60):
            since = rng.choice((0, 1, NOW, NOW + 1, NOW - rng.random() * 6 * DAY, rng.choice(jobs)["completed"] or 5))
            user, active = rng.choice((None, "L900000001", "nobody")), rng.random() < .6
            where = "%s created >= ? OR started >= ? OR ended >= ?" % ("active = 1 OR" if active else "")
            want = [(r["key"], r["user"]) for r in self.store._rows(
                "SELECT key, user FROM jobs WHERE " + where + " ORDER BY created, key", (since,) * 3)]
            self.assertEqual([(r.key, r.user) for r in self.store.runs_since(since, user, active)],
                             [x for x in want if user in (None, x[1])], (since, user, active))
            if rng.random() < .1:
                self.store.upsert_jobs([dict(rng.choice(jobs), phase="failed", updated=NOW + 1, completed=NOW)], seen=NOW)

    def reads(self, since, **kw):
        """How often the database is asked for what ``runs_since`` answers."""
        with mock.patch.object(self.store, "_fetch", side_effect=self.store._fetch) as fetch:
            self.names(since, **kw)
        return fetch.call_count

    def test_read_once_after_a_round(self):
        some = [job("a", "running", NOW), job("b", "succeeded", NOW, completed=NOW, user="L900000002")]
        self.store.upsert_jobs(some, seen=NOW)
        self.assertEqual([self.reads(t) for t in (NOW - DAY, NOW - DAY, NOW, NOW - 2 * DAY, NOW - DAY)], [1, 0, 0, 1, 0])
        self.assertEqual(self.reads(NOW, user="L900000002", active=False), 0)
        self.store.add_history({"t": NOW})  # no news about a job
        self.store.add_event(NOW, "info", "x", "t")
        self.store.upsert_jobs([], seen=NOW)
        self.assertEqual(self.reads(NOW), 0)
        for write, names in ((lambda: self.store.upsert_jobs([job("c", "queued", NOW)], seen=NOW), ["a", "b", "c"]),
                             (lambda: self.store.prune(NOW + 1), ["a", "c"]),
                             (self.store.reset_workspace_data, [])):
            write()
            self.assertEqual(self.names(NOW - DAY), names)
            self.assertEqual(self.reads(NOW - DAY), 0)

    def test_another_panel_writes(self):
        self.store.upsert_jobs([job("a", "queued", NOW)], seen=NOW)
        self.assertEqual(self.names(0), ["a"])
        other = Store(self.store.path)
        try:
            other.upsert_jobs([job("a", "running", NOW + 1, started=NOW), job("b", "running", NOW)], seen=NOW)
            self.assertEqual([(r.name, r.phase) for r in self.store.runs_since(0)], [("a", "running"), ("b", "running")])
            self.assertEqual(self.reads(0), 0)
        finally:
            other.close()

    def test_a_write_that_fails(self):
        self.store.upsert_jobs([job("a", "queued", NOW)], seen=NOW)
        self.assertEqual(self.names(0), ["a"])
        with self.assertRaises(sqlite3.Error):
            self.store.upsert_jobs([job("b", "queued", NOW), job("c", "queued", NOW, started=[1])], seen=NOW)
        self.assertEqual(self.names(0), ["a"])

    def test_columns_follow_the_job(self):
        self.store.upsert_jobs([job("a", "queued", NOW, uid="u", display_name="agent-1", gpus=1)], seen=NOW)
        self.store.upsert_jobs([job("a", "running", NOW + 1, uid="u", display_name="rm-1", gpus=4, nodes=2)], seen=NOW)
        run, = self.store.runs_since(0)
        self.assertEqual((run.display_name, run.gpus, run.nodes, run.phase, run.ended), ("rm-1", 4, 2, "running", None))


class CardSampleTests(unittest.TestCase):
    KEY_A, KEY_B = "pt-demo0001:u1", "pt-demo0002:u2"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "panel.db")
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def count(self, table):
        return self.store._rows("SELECT COUNT(*) FROM %s" % table)[0][0]

    def test_order_and_rounding(self):
        a, b = self.KEY_A, self.KEY_B
        self.store.add_gpu_samples(NOW, [(b + "|w0", 0, b, 1, 2, 3, 4), (a + "|w0", 10, a, None, None, None, None),
                                         (a + "|w0", 9, a, 91.26, 55.55001, 61, 512.349)])
        self.store.add_gpu_samples(NOW - 300, [(a + "|w0", 9, a, 0.04, 100, 60.0, 80)])
        self.store.add_gpu_samples(NOW + 300, iter([(a + "|w1", 0, a, 5, 5, 5, 5)]))
        self.assertEqual(self.store.gpu_samples_since(NOW - DAY), [
            (NOW - 300, a + "|w0", 9, a, 0.0, 100.0, 60.0, 80.0),
            (NOW, a + "|w0", 9, a, 91.3, 55.6, 61.0, 512.3),
            (NOW, a + "|w0", 10, a, None, None, None, None),
            (NOW + 300, a + "|w1", 0, a, 5.0, 5.0, 5.0, 5.0),
            (NOW, b + "|w0", 0, b, 1.0, 2.0, 3.0, 4.0)])
        self.assertEqual([s[0] for s in self.store.gpu_samples_since(NOW)], [NOW, NOW, NOW + 300, NOW])
        self.assertEqual({s[3] for s in self.store.gpu_samples_since(0, job_key=b)}, {b})
        self.assertEqual(self.store.gpu_samples_since(0, job_key="pt-demo0001"), [])  # the key, not the name
        self.assertEqual(self.store.gpu_samples_since(NOW + 301), [])

    def test_the_use_of_every_run(self):
        a, b, c = self.KEY_A, self.KEY_B, "pt-demo0003:u3"
        for t, rows in ((NOW, [("|w0", 0, a, 90), ("|w1", 0, a, 30), ("|w0", 0, b, None)]),
                        (NOW + 300, [("|w0", 0, a, 60.5), ("|w0", 0, b, 12), ("|w0", 0, c, None)])):
            self.store.add_gpu_samples(t, [(key + w, gpu, key, util, 1, 1, 1) for w, gpu, key, util in rows])
        # Over all cards of a run. A reading without a utilisation, as of a slice, is none.
        self.assertEqual(self.store.gpu_use_since(0), {a: (180.5, 3), b: (12.0, 1)})
        self.assertEqual(self.store.gpu_use_since(NOW + 1), {a: (60.5, 1), b: (12.0, 1)})
        self.assertEqual(self.store.gpu_use_since(NOW + 301), {})

    def test_a_card_is_stored_once(self):
        a = self.KEY_A
        for t, util in ((NOW, 10), (NOW + 300, 20), (NOW + 300, 30)):  # the last one again, corrected
            self.store.add_gpu_samples(t, [(a + "|w0", 0, a, util, 1, 1, 1)])
        self.assertEqual([(s[0], s[4]) for s in self.store.gpu_samples_since(0)], [(NOW, 10.0), (NOW + 300, 30.0)])
        self.assertEqual([tuple(r) for r in self.store._rows("SELECT node, gpu, job_key, first, last FROM gpu_cards")],
                         [(a + "|w0", 0, a, NOW, NOW + 300)])
        self.store.add_gpu_samples(NOW, [])
        self.assertEqual(self.count("gpu_samples"), 2)

    def test_a_round_is_stored_whole_or_not_at_all(self):
        a = self.KEY_A
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.add_gpu_samples(NOW, [(a + "|w0", 0, a, 1, 1, 1, 1), (a + "|w0", None, a, 1, 1, 1, 1)])
        self.store.kv_set("x", 1)  # the next commit brings nothing of it
        self.assertEqual((self.count("gpu_cards"), self.count("gpu_samples")), (0, 0))

    def test_prune_follows_the_retention(self):
        a, b, c = self.KEY_A, self.KEY_B, "pt-demo0003:u3"
        for t, keys in ((NOW - 2 * DAY, (a, b, c)), (NOW - DAY, (a, b)), (NOW, (a,))):
            self.store.add_gpu_samples(t, [(k + "|w0", 0, k, 1, 1, 1, 1) for k in keys])
        self.store.prune(NOW - DAY, detail_cutoff=NOW)
        self.assertEqual([(s[0], s[3]) for s in self.store.gpu_samples_since(0)],
                         [(NOW - DAY, a), (NOW, a), (NOW - DAY, b)])
        self.assertEqual((self.count("gpu_cards"), self.count("gpu_samples")), (2, 3))
        # The id of a card that is gone may be used again; the samples must not mix.
        self.store.add_gpu_samples(NOW, [("z|w0", 3, "z", 9, 9, 9, 9)])
        self.assertEqual([(s[3], s[4]) for s in self.store.gpu_samples_since(0)],
                         [(a, 1.0), (a, 1.0), (b, 1.0), ("z", 9.0)])

    def test_survives_a_restart_and_goes_with_the_account(self):
        def add():
            self.store.add_gpu_samples(NOW, [(self.KEY_A + "|w0", 0, self.KEY_A, 1, 1, 1, 1)])
        add()
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(len(self.store.gpu_samples_since(0)), 1)
        for reset in (self.store.reset_gpu_data, self.store.reset_workspace_data):
            reset()
            self.assertEqual((self.count("gpu_cards"), self.count("gpu_samples")), (0, 0))
            add()


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "panel.db")
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    @staticmethod
    def row(day, project="", hours=1.0, **kw):
        return dict({"day": day, "project": project, "name": project, "gpu_hours": hours, "spot_hours": hours,
                     "reserved_hours": 0.0, "util_hours": None, "runs": 2, "finished": 1, "failed": 2, "reclaimed": 1,
                     "never_started": 1, "stopped": 3, "peak_gpus": 8}, **kw)

    def days(self, since="0000-00-00"):
        return [(r["day"], r["project"], r["gpu_hours"]) for r in self.store.usage_since(since)]

    def test_write_and_read(self):
        rows = [self.row("2026-12-21", "agent", 5.25, name="Agent RL", util_hours=3.5), self.row("2026-12-21", "", 7.0),
                self.row("2026-12-20", "rm", 1.5, name="奖励模型")]
        self.store.upsert_usage(iter(rows))
        self.assertEqual(self.store.usage_since("2026-12-01"), [rows[2], rows[1], rows[0]])  # by day and project
        self.assertEqual(tuple(self.store.usage_since("2026-12-21")[0]), USAGE_FIELDS)
        self.assertEqual(self.store.usage_since("2026-12-22"), [])
        self.store.upsert_usage([self.row("2026-12-21", "agent", 6.0)])
        self.assertEqual(self.days("2026-12-21"), [("2026-12-21", "", 7.0), ("2026-12-21", "agent", 6.0)])
        self.store.upsert_usage([])
        self.store.upsert_usage([{"day": "2026-12-22", "project": "", "other": 1}])  # unknown figures are null
        self.assertEqual(self.store.usage_since("2026-12-22"),
                         [dict(dict.fromkeys(USAGE_FIELDS), day="2026-12-22", project="")])

    def test_whole_days_replace_what_was_there(self):
        for day in ("2026-12-20", "2026-12-21"):
            self.store.upsert_usage([self.row(day), self.row(day, "agt"), self.row(day, "eval")])
        # A rule has joined agt with agent since.
        self.store.upsert_usage([self.row("2026-12-21", p, 2.0) for p in ("", "agent")], whole_days=True)
        self.assertEqual(self.days(), [("2026-12-20", "", 1.0), ("2026-12-20", "agt", 1.0), ("2026-12-20", "eval", 1.0),
                                       ("2026-12-21", "", 2.0), ("2026-12-21", "agent", 2.0)])

    def test_a_day_is_replaced_whole_or_not_at_all(self):
        self.store.upsert_usage([self.row("2026-12-21")])
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.upsert_usage([self.row("2026-12-21", "agent"), self.row("2026-12-21", None)], whole_days=True)
        self.store.kv_set("x", 1)
        self.assertEqual(self.days(), [("2026-12-21", "", 1.0)])

    def test_kept_for_400_days(self):
        def stored():
            return sorted({r["day"] for r in self.store.usage_since("")})
        days = [(datetime.date(2025, 11, 15) + datetime.timedelta(n)).isoformat() for n in range(402)]
        self.assertEqual((days[0], days[-1]), ("2025-11-15", "2026-12-21"))
        self.store.upsert_usage([self.row(d, p) for d in days[:-1] for p in ("", "agent")])
        self.store.prune(NOW + 90 * DAY)  # whatever the retention is
        self.assertEqual(stored(), days[:-1])
        self.store.upsert_usage([self.row(days[-1])])
        self.assertEqual(stored(), days[1:])  # today and 400 days before it
        self.store.upsert_usage([self.row(days[1], hours=2.0)])  # an old day once more
        self.assertEqual(stored(), days[1:])
        # One day written while the clock was years ahead does not cost the history.
        self.store.upsert_usage([self.row("2035-01-01")])
        self.assertEqual(stored(), days[2:] + ["2035-01-01"])
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(stored(), days[2:] + ["2035-01-01"])

    def test_goes_with_the_workspace_and_the_account(self):
        for reset in (self.store.reset_gpu_data, self.store.reset_workspace_data):
            self.store.upsert_usage([self.row("2026-12-21")])
            self.store.kv_set("ws:project_slots", {"agent": {"slot": 0, "seen": NOW}})
            reset()
            self.assertEqual((self.days(), self.store.kv_get("ws:project_slots")), ([], None))


class LendingTests(unittest.TestCase):
    """Who lent what over time: one row for every stretch of it, written when something changes."""

    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.run_jobs(self.store)

    @staticmethod
    def run_jobs(store, names=("pt-1", "pt-2")):
        store.upsert_jobs([job(n, "running", NOW, started=NOW - DAY) for n in names])

    @staticmethod
    def pool(*lent, files=True):
        """The block of pool.read_pool with these nodes: (job, line that it serves, since in minutes from NOW)."""
        jobs = {"pt-home": {"owner": "line-a", "serving": None, "since": None, "slot": "g00"}}
        for name, line, *since in lent:
            jobs[name] = {"owner": "line-a", "serving": line, "since": NOW + since[0] * 60 if since else None, "slot": "g01"}
        return {"lines": [], "jobs": jobs, "standard": None} if files else None

    def look(self, minute, *lent, **kw):
        """What the block says after that look: {job: since when it is lent, in minutes from NOW}."""
        pool = self.pool(*lent, **kw)
        self.store.note_lending(pool, NOW + minute * 60)
        jobs = pool["jobs"] if pool else {}
        return {job: None if j["since"] is None else (j["since"] - NOW) / 60 for job, j in jobs.items() if j["serving"]}

    def restart(self):
        """The panel was closed and is opened again."""
        self.store._looked = None

    def spans(self, reading=False, store=None):
        """[(job, line, first, last, open)], the times in minutes from NOW."""
        return [(s.job, s.line, round((s.first - NOW) / 60, 2), round((s.last - NOW) / 60, 2), s.open)
                for s in (store or self.store).lending_since(0)[1] if s.job or reading]

    def test_written_when_it_changes(self):
        self.look(0)
        self.assertEqual(self.store.lending_since(0)[0], NOW)
        self.look(1, ("pt-1", "line-b", .75))
        written = self.store._db.total_changes
        for i in range(8):
            self.look(1.5 + i / 2, ("pt-1", "line-b", .75))
        self.assertEqual(self.store._db.total_changes, written)
        self.assertEqual(self.spans(), [("pt-1", "line-b", .75, 1, 1)])
        self.look(6, ("pt-1", "line-b", .75))  # five minutes later: how far it has come
        self.assertEqual(self.spans(), [("pt-1", "line-b", .75, 6, 1)])
        self.look(6.5)
        self.assertEqual(self.spans(True), [("", "", 0, 6.5, 1), ("pt-1", "line-b", .75, 6.5, 0)])

    def test_from_one_line_to_the_next(self):
        self.look(0, ("pt-1", "line-b", -30), ("pt-2", "line-b"))
        self.look(10, ("pt-1", "line-c", 9), ("pt-2", "line-c"))
        # One card is never lent twice at a time. Without a time in the file, the look has to do.
        self.assertEqual(self.spans(), [("pt-1", "line-b", -30, 9, 0), ("pt-2", "line-b", 0, 10, 0),
                                        ("pt-1", "line-c", 9, 10, 1), ("pt-2", "line-c", 10, 10, 1)])

    def test_the_second_visit(self):
        # The file has the time of the first one, which is over, noted or not.
        self.look(0, ("pt-1", "line-b", -2))
        self.look(2)
        self.look(20, ("pt-1", "line-b", -2), ("pt-2", "line-b", -40))
        self.assertEqual([s[:3] for s in self.spans()], [("pt-1", "line-b", -2), ("pt-1", "line-b", 20), ("pt-2", "line-b", 20)])

    def test_since_when_a_node_is_lent(self):
        """The file has the first visit to a line. What was seen since then counts for more."""
        lent = ("pt-1", "line-b", -2), ("pt-2", "line-b")
        self.assertEqual(self.look(0, *lent), {"pt-1": -2, "pt-2": None})  # nothing is made up
        self.assertEqual(self.look(1), {})
        for minute in (20, 21, 50):
            self.assertEqual(self.look(minute, *lent), {"pt-1": 20, "pt-2": None})
        self.assertEqual(self.look(60, ("pt-1", "line-c", 55)), {"pt-1": 55})  # the file is quicker than this look
        self.assertEqual(self.look(61, ("pt-1", "line-c", 58)), {"pt-1": 58})  # was elsewhere between two looks
        self.restart()
        self.assertEqual(self.look(400, ("pt-1", "line-c", 55)), {"pt-1": 55})
        with full_disk(self.store), self.assertRaises(sqlite3.OperationalError):
            self.look(401)
        self.assertEqual(self.look(402, ("pt-9", "line-b", 3)), {"pt-9": 3})  # no job of the list: nothing is noted

    def test_while_the_panel_was_closed(self):
        for minute in (0, 5):
            self.look(minute, ("pt-1", "line-b", -5), ("pt-2", "line-b", -5))
        self.run_jobs(self.store, ("pt-3", "pt-4", "pt-5"))
        self.restart()
        self.look(300, ("pt-1", "line-b", -5), ("pt-3", "line-c", 100), ("pt-4", "line-c", -200), ("pt-5", "line-c"))
        self.assertEqual(self.spans(True), [
            ("", "", 0, 5, 0),
            ("pt-1", "line-b", -5, 300, 1),  # it went on all the time
            ("pt-2", "line-b", -5, 5, 0),    # over when it was last seen
            ("", "", 300, 300, 1),
            ("pt-3", "line-c", 100, 300, 1),
            ("pt-4", "line-c", 300, 300, 1),  # not at -200: it was at home when the panel was closed
            ("pt-5", "line-c", 300, 300, 1)])

    def test_a_short_pause_is_none(self):
        self.look(0, ("pt-1", "line-b"), ("pt-2", "line-b"))
        self.restart()
        self.look(MAX_AGE / 60, ("pt-1", "line-b"))
        self.assertEqual(self.spans(True), [("", "", 0, 30, 1), ("pt-1", "line-b", 0, 30, 1), ("pt-2", "line-b", 0, 30, 0)])

    def test_without_files_nothing_is_known(self):
        self.look(0, ("pt-1", "line-b"))
        for minute in (10, 20):
            self.look(minute, files=False)
        self.look(30, ("pt-1", "line-b"))
        self.assertEqual(self.spans(True), [("", "", 0, 10, 0), ("pt-1", "line-b", 0, 10, 0), ("", "", 30, 30, 1),
                                            ("pt-1", "line-b", 30, 30, 1)])
        self.assertEqual(self.store.lending_since(NOW + 1000), (NOW, self.store.lending_since(0)[1][2:]))

    def test_nothing_is_written_without_a_pool(self):
        written = self.store._db.total_changes
        for minute in range(100):
            self.look(minute, files=False)
        self.assertEqual((self.store._db.total_changes, self.store.lending_since(0)), (written, (None, [])))

    def test_only_jobs_that_run(self):
        self.store.upsert_jobs([job("pt-2", "failed", NOW + 1, completed=NOW)])
        self.look(0, ("pt-1", "line-b"), ("pt-2", "line-b"), ("pt-made-up", "line-b"))
        self.assertEqual([s[0] for s in self.spans()], ["pt-1"])
        self.store.upsert_jobs([job("pt-1", "failed", NOW + 1, completed=NOW)])
        self.look(1, ("pt-1", "line-b"))
        self.assertEqual(self.spans(), [("pt-1", "line-b", 0, 1, 0)])

    def test_what_is_added_goes_on_from_what_was_there(self):
        self.look(0, ("pt-1", "line-b"), ("pt-2", "line-b"))
        self.look(5, ("pt-1", "line-b"), ("pt-2", "line-b"))
        t = NOW + 300
        self.store.add_lending([READING + (t, t + 600, 1), ("pt-1", "line-a", "line-b", t, t + 600, 1)])
        self.assertEqual(self.spans(True), [("", "", 0, 15, 1), ("pt-1", "line-b", 0, 15, 1), ("pt-2", "line-b", 0, 5, 0)])
        self.assertEqual(self.look(20, ("pt-1", "line-b", 0)), {"pt-1": 0})
        t = NOW + 1500  # some time was left out: nobody knows about that
        self.store.add_lending([READING + (t, t + 60, 1), ("pt-1", "line-a", "line-b", t, t + 30, 0),
                                ("pt-1", "line-a", "line-c", t + 30, t + 60, 1)])
        self.assertEqual(self.spans(True), [
            ("", "", 0, 20, 0), ("pt-1", "line-b", 0, 20, 0), ("pt-2", "line-b", 0, 5, 0),
            ("", "", 25, 26, 1), ("pt-1", "line-b", 25, 25.5, 0), ("pt-1", "line-c", 25.5, 26, 1)])

    def test_a_scheduler_that_changes_its_mind_all_the_time(self):
        with mock.patch.object(store_mod, "MAX_POOL_SPANS", 20):
            for i in range(100):
                self.look(i, ("pt-1", "line-%d" % i))
        self.assertEqual([s[1] for s in self.spans()], ["line-%d" % i for i in range(80, 100)])
        self.assertEqual(self.store.lending_since(0)[0], NOW)  # that somebody looks goes on

    def test_a_clock_that_is_set(self):
        self.look(0, ("pt-1", "line-b", 0))
        self.look(60 * 24 * 365, ("pt-1", "line-b", 0))
        self.look(1, ("pt-1", "line-b", 0))
        self.look(2, ("pt-1", "line-b", 0))
        self.look(3)
        self.assertEqual(max(s[3] for s in self.spans(True)), 3)

    def test_two_panels_on_one_folder(self):
        with tempfile.TemporaryDirectory() as d:
            stores = [Store(os.path.join(d, "panel.db")) for _ in range(2)]
            try:
                self.run_jobs(stores[0])
                for i in range(60):
                    lent = [("pt-1", "line-b" if 10 <= i < 40 else "line-c", 10 if 10 <= i < 40 else None)][:i < 50]
                    lent = [x if x[2] is not None else x[:2] for x in lent]
                    for k, store in enumerate(stores):
                        store.note_lending(self.pool(*lent), NOW + 60 * i + 15 * k)
                self.assertEqual([s[:3] + s[4:] for s in self.spans(store=stores[0])],
                                 [("pt-1", "line-c", 0, 0), ("pt-1", "line-b", 10, 0), ("pt-1", "line-c", 40, 0)])
                self.assertEqual(stores[0].lending_since(0), stores[1].lending_since(0))
            finally:
                for store in stores:
                    store.close()

    def test_a_store_that_refuses(self):
        self.look(0, ("pt-1", "line-b"))
        for minute in (1, 2, 3):
            with full_disk(self.store), self.assertRaises(sqlite3.OperationalError):
                self.look(minute)
        self.assertEqual(self.spans(), [("pt-1", "line-b", 0, 0, 1)])
        self.look(4)
        self.assertEqual(self.spans(), [("pt-1", "line-b", 0, 4, 0)])

    def test_kept_as_long_as_the_runs(self):
        self.look(0, ("pt-1", "line-b"))
        self.look(10, ("pt-2", "line-b"))
        self.look(20, ("pt-2", "line-b"))
        self.store.prune(NOW + 600)
        self.assertEqual([s[0] for s in self.spans()], ["pt-1", "pt-2"])
        self.store.prune(NOW + 601)
        self.assertEqual([s[0] for s in self.spans()], ["pt-2"])
        self.store.prune(NOW + 1201)  # nobody has looked since then
        self.assertEqual(self.spans(True), [])
        for reset in (self.store.reset_gpu_data, self.store.reset_workspace_data):
            self.run_jobs(self.store)
            self.look(100, ("pt-1", "line-b"))
            self.assertEqual(len(self.spans(True)), 2)
            reset()
            self.assertEqual((self.spans(True), self.store._looked), ([], None))

    def test_the_hours_are_right(self):
        """Nodes that wander between the lines, looked at every half minute, against what they really did."""
        rng = random.Random(5)
        names, lines, day = ["pt-%d" % i for i in range(1, 7)], ("line-a", "line-b", "line-c"), 1440
        self.run_jobs(self.store, names)
        course = {}  # name -> [(from minute, line)]
        for name in names:
            t, course[name] = 0.0, []
            while t < day:
                course[name].append((t, rng.choice(lines)))
                t += rng.uniform(5, 200)

        def state(name, minute):
            some = [(t, line) for t, line in course[name] if t <= minute]
            line = some[-1][1]
            return line, min(t for t, x in some if x == line)  # the file has the time of the first visit

        for i in range(2 * day + 1):
            now = [(name,) + state(name, i / 2) for name in names]
            self.look(i / 2, *(x for x in now if x[1] != "line-a"))
        start, spans = self.store.lending_since(0)
        got = history_answer(spans, start, self.store.runs_named(names, "L900000001"), {}, NOW + day * 60, 24)
        for pair in got["pairs"]:
            want = sum(min(b, day) - a for some in course.values()
                       for (a, line), (b, _) in zip(some, some[1:] + [(day, None)]) if line == pair["to"]) / 60
            self.assertAlmostEqual(pair["gpu_hours"], want, delta=.25)
        self.assertEqual(sorted(p["to"] for p in got["pairs"]), ["line-b", "line-c"])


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

    def test_a_round_is_saved_whole_or_not_at_all(self):
        card = ("pt-demo0001:u1|w0", 0, "pt-demo0001:u1", 91.26, 50, 60, 500)
        self.store.add_gpu_round(NOW, [{"key": "a|w0"}], {"t": NOW, "util": 91.3}, [card], {"sampled": 1})
        self.assertEqual([r["key"] for r in self.store.latest_gpu_nodes(0)], ["a|w0"])
        self.assertEqual(self.store.gpu_history_since(0), [{"t": NOW, "util": 91.3}])
        self.assertEqual(self.store.gpu_samples_since(0), [(NOW,) + card[:3] + (91.3, 50.0, 60.0, 500.0)])
        self.assertEqual(self.store.kv_get("ws:gpu_round"), {"sampled": 1})
        for rows, info in (([card, ("x|w0", 0)], {"sampled": 2}), ([card], {"sampled": object()})):
            with self.assertRaises((IndexError, TypeError)):
                self.store.add_gpu_round(NOW + 300, [{"key": "b|w0"}], {"t": NOW + 300}, rows, info)
            self.assertEqual((len(self.store.latest_gpu_nodes(0)), len(self.store.gpu_history_since(0)),
                              len(self.store.gpu_samples_since(0)), self.store.kv_get("ws:gpu_round")),
                             (1, 1, 1, {"sampled": 1}))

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
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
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
        account = ("ws:gpu_round_at", "ws:gpu_round", "ws:project_slots", "ws:pool_lines", "ws:usage")
        for k in account + ("ws:watermark", "workspace"):
            self.store.kv_set(k, NOW)
        self.store.reset_gpu_data()
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertEqual(self.store.latest_gpu_nodes(0), [])
        self.assertEqual([self.store.kv_get(k) for k in account], [None] * 5)
        self.assertEqual(self.store.kv_get("ws:watermark"), NOW)
        self.assertEqual(self.store.kv_get("workspace"), NOW)
        self.assertEqual(len(self.store.history_since(0)), 1)


if __name__ == "__main__":
    unittest.main()
