"""SQLite storage for normalized jobs, history samples, events and small state.

One connection guarded by one lock; WAL journal so readers do not block.
Only normalized (whitelisted) job dicts are stored.
"""

import json
import os
import sqlite3
import threading

from .model import ACTIVE_PHASES, end_time, job_key

SCHEMA_VERSION = 4

# One row per run: a job name can be reused once the earlier job is deleted, so rows are
# keyed by name and uid (see model.job_key).
SCHEMA = """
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

_UPSERT = """
INSERT INTO jobs (key, name, user, cluster, quota, phase, created, started, ended, updated, seen, active, data)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(key) DO UPDATE SET
    name=excluded.name, user=excluded.user, cluster=excluded.cluster, quota=excluded.quota, phase=excluded.phase,
    created=excluded.created, started=excluded.started, ended=excluded.ended,
    updated=excluded.updated, seen=excluded.seen, active=excluded.active, data=excluded.data
WHERE excluded.updated IS NULL OR jobs.updated IS NULL OR excluded.updated >= jobs.updated
"""


class Store:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._migrate()
            self._db.executescript(SCHEMA)
            self._db.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
            self._db.commit()

    def _migrate(self):
        """Version 1 keyed jobs by name only: drop that cache and let the collector refill it.

        Version 3 only added the GPU tables and version 4 the AOSS samples; the schema script
        creates them."""
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        cols = [r[1] for r in self._db.execute("PRAGMA table_info(jobs)").fetchall()]
        if cols and "key" not in cols:
            self._db.execute("DROP TABLE jobs")
            self._db.execute("DELETE FROM kv WHERE k IN ('ws:watermark', 'ws:synced_at', "
                             "'ws:backfill_done', 'ws:coverage_from')")

    def close(self):
        with self._lock:
            self._db.close()

    def _rows(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # -------------------------------------------------------------- jobs

    def upsert_jobs(self, jobs, seen=None):
        """Insert or update jobs; an older ``updated`` never overwrites a newer one."""
        rows = []
        for j in jobs:
            active = 1 if j.get("phase") in ACTIVE_PHASES else 0
            rows.append((job_key(j), j["name"], j.get("user"), j.get("cluster"), j.get("quota"), j.get("phase"),
                         j.get("created"), j.get("started"), None if active else end_time(j),
                         j.get("updated"), seen, active,
                         json.dumps(j, ensure_ascii=False, sort_keys=True)))
        if not rows:
            return
        with self._lock:
            self._db.executemany(_UPSERT, rows)
            self._db.commit()

    def _jobs(self, where, args=()):
        return [json.loads(r["data"]) for r in self._rows("SELECT data FROM jobs WHERE " + where, args)]

    def get_job(self, name):
        """The newest run with this name."""
        rows = self._jobs("name = ? ORDER BY created DESC LIMIT 1", (name,))
        return rows[0] if rows else None

    def get_run(self, key):
        """``(job, seen)`` for one run, where ``seen`` is when it was last listed; or None."""
        rows = self._rows("SELECT data, seen FROM jobs WHERE key = ?", (key,))
        return (json.loads(rows[0]["data"]), rows[0]["seen"]) if rows else None

    def active_names(self):
        return {r["name"]: r["user"] for r in self._rows("SELECT name, user FROM jobs WHERE active = 1")}

    def active_runs(self):
        """``{key: (name, user)}`` of runs stored as active."""
        return {r["key"]: (r["name"], r["user"])
                for r in self._rows("SELECT key, name, user FROM jobs WHERE active = 1")}

    def active_jobs(self):
        return self._jobs("active = 1")

    def jobs_in_window(self, since):
        return self._jobs("active = 1 OR created >= ? OR started >= ? OR ended >= ?", (since, since, since))

    def jobs_started_since(self, since):
        return self._jobs("started >= ?", (since,))

    def jobs_created_since(self, since):
        return self._jobs("created >= ?", (since,))

    def count_jobs(self):
        return self._rows("SELECT COUNT(*) AS n FROM jobs")[0]["n"]

    # ----------------------------------------------------------- history

    def add_history(self, point):
        with self._lock:
            self._db.execute("INSERT INTO history (t, data) VALUES (?, ?)",
                             (point["t"], json.dumps(point, separators=(",", ":"))))
            self._db.commit()

    def history_since(self, since):
        return [json.loads(r["data"]) for r in
                self._rows("SELECT data FROM history WHERE t >= ? ORDER BY t", (since,))]

    # ------------------------------------------------------------ events

    def add_event(self, t, level, kind, title, body="", job=None, dedupe=None):
        """Insert an event; returns its id, or None if ``dedupe`` was already used."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO events (t, level, kind, title, body, job, dedupe) "
                "VALUES (?,?,?,?,?,?,?)", (t, level, kind, title, body, job, dedupe))
            self._db.commit()
            return cur.lastrowid if cur.rowcount else None

    @staticmethod
    def _event(r):
        return {"id": r["id"], "t": r["t"], "level": r["level"], "kind": r["kind"],
                "title": r["title"], "body": r["body"], "job": r["job"]}

    def events_after(self, after_id=0, limit=100):
        rows = self._rows("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit))
        return [self._event(r) for r in rows]

    def recent_events(self, limit=50):
        rows = self._rows("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        return [self._event(r) for r in rows]

    def last_event_id(self):
        rows = self._rows("SELECT MAX(id) AS m FROM events")
        return rows[0]["m"] or 0

    # --------------------------------------------------------------- afs

    def add_afs_sample(self, t, used_bytes, quota_bytes):
        with self._lock:
            self._db.execute("INSERT INTO afs_samples (t, used_bytes, quota_bytes) VALUES (?,?,?)",
                             (t, used_bytes, quota_bytes))
            self._db.commit()

    def afs_samples_since(self, since):
        return [(r["t"], r["used_bytes"]) for r in
                self._rows("SELECT t, used_bytes FROM afs_samples WHERE t >= ? ORDER BY t", (since,))]

    def clear_afs_samples(self):
        """Forget usage samples (used when the AFS volume or directory changes)."""
        with self._lock:
            self._db.execute("DELETE FROM afs_samples")
            self._db.commit()

    # -------------------------------------------------------------- aoss

    def add_aoss_sample(self, t, bucket, total_bytes, objects, truncated):
        """Totals of one good scan of a bucket (``bucket`` is the configured bucket spec)."""
        with self._lock:
            self._db.execute("INSERT INTO aoss_samples (t, bucket, bytes, objects, truncated) VALUES (?,?,?,?,?)",
                             (t, bucket, total_bytes, objects, 1 if truncated else 0))
            self._db.commit()

    def aoss_samples_since(self, since, bucket=None):
        """``[{"t", "bucket", "bytes", "objects", "truncated"}]`` in time order."""
        sql = "SELECT t, bucket, bytes, objects, truncated FROM aoss_samples WHERE t >= ?"
        args = [since]
        if bucket is not None:
            sql += " AND bucket = ?"
            args.append(bucket)
        return [{"t": r["t"], "bucket": r["bucket"], "bytes": r["bytes"], "objects": r["objects"],
                 "truncated": bool(r["truncated"])} for r in self._rows(sql + " ORDER BY t", args)]

    # ---------------------------------------------------------------- kv

    def kv_get(self, key, default=None):
        rows = self._rows("SELECT v FROM kv WHERE k = ?", (key,))
        return json.loads(rows[0]["v"]) if rows else default

    def kv_set(self, key, value):
        with self._lock:
            self._db.execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                             (key, json.dumps(value)))
            self._db.commit()

    # --------------------------------------------------------------- gpu

    def add_gpu_point(self, point):
        """One averaged GPU sample of all my nodes (the trend)."""
        with self._lock:
            self._db.execute("INSERT INTO gpu_history (t, data) VALUES (?, ?)",
                             (point["t"], json.dumps(point, separators=(",", ":"))))
            self._db.commit()

    def gpu_history_since(self, since):
        return [json.loads(r["data"]) for r in
                self._rows("SELECT data FROM gpu_history WHERE t >= ? ORDER BY t", (since,))]

    def add_gpu_nodes(self, t, nodes):
        """Latest record of each sampled node; kept only for a short time (see prune)."""
        rows = [(t, n["key"], json.dumps(n, ensure_ascii=False, separators=(",", ":"))) for n in nodes]
        if not rows:
            return
        with self._lock:
            self._db.executemany("INSERT INTO gpu_nodes (t, node, data) VALUES (?, ?, ?)", rows)
            self._db.commit()

    def latest_gpu_nodes(self, since):
        """The newest saved record of each node written at or after ``since``."""
        rows = self._rows(
            "SELECT g.data FROM gpu_nodes g JOIN (SELECT node, MAX(t) AS mt FROM gpu_nodes WHERE t >= ? "
            "GROUP BY node) m ON g.node = m.node AND g.t = m.mt", (since,))
        out, seen = [], set()
        for r in rows:
            rec = json.loads(r["data"])
            if rec.get("key") not in seen:
                seen.add(rec.get("key"))
                out.append(rec)
        return out

    # ----------------------------------------------------------- upkeep

    def prune(self, cutoff, detail_cutoff=None):
        """Drop data older than ``cutoff``; per-node GPU rows older than ``detail_cutoff`` too."""
        with self._lock:
            self._db.execute("DELETE FROM jobs WHERE active = 0 AND COALESCE(ended, created, 0) < ?",
                             (cutoff,))
            self._db.execute("DELETE FROM history WHERE t < ?", (cutoff,))
            self._db.execute("DELETE FROM events WHERE t < ?", (cutoff,))
            self._db.execute("DELETE FROM afs_samples WHERE t < ?", (cutoff,))
            self._db.execute("DELETE FROM gpu_history WHERE t < ?", (cutoff,))
            self._db.execute("DELETE FROM aoss_samples WHERE t < ?", (cutoff,))
            self._db.execute("DELETE FROM gpu_nodes WHERE t < ?",
                             (cutoff if detail_cutoff is None else max(cutoff, detail_cutoff),))
            self._db.commit()

    def reset_gpu_data(self):
        """Drop the GPU trend and per-node rows (used when the account changes: they were
        sampled from the previous account's nodes)."""
        with self._lock:
            for table in ("gpu_history", "gpu_nodes"):
                self._db.execute("DELETE FROM %s" % table)
            self._db.execute("DELETE FROM kv WHERE k IN ('ws:gpu_round', 'ws:gpu_round_at')")
            self._db.commit()

    def reset_workspace_data(self):
        """Drop cached jobs and samples (used when the workspace changes)."""
        with self._lock:
            for table in ("jobs", "history", "afs_samples", "gpu_history", "gpu_nodes"):
                self._db.execute("DELETE FROM %s" % table)
            self._db.execute("DELETE FROM kv WHERE k LIKE 'ws:%'")
            self._db.commit()
