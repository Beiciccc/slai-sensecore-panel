"""SQLite storage for normalized jobs, history samples, events and small state.

One connection guarded by one lock; WAL journal so readers do not block.
Only normalized (whitelisted) job dicts are stored.
"""

import contextlib
import json
import os
import sqlite3
import threading
from collections import namedtuple

from .metrics import r1
from .model import ACTIVE_PHASES, end_time, job_key, text
from .pool import READING, Span, follow, lent_now, tell_since

SCHEMA_VERSION = 5
# The daily usage is small and cannot be worked out again once the runs are pruned, so this many
# days before the newest one are kept, whatever retention_days says.
USAGE_KEEP_DAYS = 400
# Of who lent what, one for each time that a node turns to another line. Schedulers that change their minds
# all the time must not fill the disk.
MAX_POOL_SPANS = 50000

# One run as the statistics need it: key is model.job_key, ended is None while the run is active.
Run = namedtuple("Run", "key name uid display_name user cluster cluster_display quota gpus mig nodes "
                        "created started ended phase")

# Columns of ``jobs`` added in version 5. They repeat what ``data`` holds, so that thousands of
# runs can be read without parsing their JSON.
RUN_COLUMNS = (("display_name", "TEXT"), ("uid", "TEXT"), ("cluster_display", "TEXT"),
               ("gpus", "INTEGER"), ("mig", "INTEGER"), ("nodes", "INTEGER"))

# Columns of ``usage_daily`` that came later. A day that was counted before that has None there.
USAGE_COLUMNS = (("never_started", "INTEGER"), ("stopped", "INTEGER"))

# The events about what happened to a run of mine are those of a kind like job_failed. "_" stands for any letter in LIKE.
_NO_RUNS = " AND kind NOT LIKE 'job!_%' ESCAPE '!'"

USAGE_FIELDS = ("day", "project", "name", "gpu_hours", "spot_hours", "reserved_hours", "util_hours", "runs",
                "finished", "failed", "never_started", "reclaimed", "stopped", "peak_gpus")

# One row per run: a job name can be reused once the earlier job is deleted, so rows are
# keyed by name and uid (see model.job_key).
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    user TEXT, cluster TEXT, quota TEXT, phase TEXT,
    created REAL, started REAL, ended REAL, updated REAL, seen REAL,
    active INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL,
    display_name TEXT, uid TEXT, cluster_display TEXT, gpus INTEGER, mig INTEGER, nodes INTEGER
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
CREATE INDEX IF NOT EXISTS events_job ON events(job);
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
CREATE TABLE IF NOT EXISTS gpu_cards (
    id INTEGER PRIMARY KEY,
    node TEXT NOT NULL, gpu INTEGER NOT NULL, job_key TEXT NOT NULL, first REAL, last REAL,
    UNIQUE(node, gpu)
);
CREATE TABLE IF NOT EXISTS gpu_samples (
    t REAL NOT NULL, card INTEGER NOT NULL, util REAL, mem REAL, temp REAL, power REAL,
    PRIMARY KEY(card, t)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS gpu_samples_t ON gpu_samples(t);
CREATE TABLE IF NOT EXISTS usage_daily (
    day TEXT NOT NULL, project TEXT NOT NULL, name TEXT, gpu_hours REAL, spot_hours REAL, reserved_hours REAL,
    util_hours REAL, runs INTEGER, finished INTEGER, failed INTEGER, reclaimed INTEGER, peak_gpus INTEGER,
    never_started INTEGER, stopped INTEGER,
    PRIMARY KEY(day, project)
);
CREATE TABLE IF NOT EXISTS pool_spans (
    id INTEGER PRIMARY KEY,
    job TEXT NOT NULL, owner TEXT NOT NULL, line TEXT NOT NULL, first REAL NOT NULL, last REAL NOT NULL,
    open INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS pool_spans_job ON pool_spans(job, last);
CREATE INDEX IF NOT EXISTS pool_spans_open ON pool_spans(open, last);
"""

# Tables about my own nodes and projects: they are cleared when the account changes.
_ACCOUNT_TABLES = ("gpu_history", "gpu_nodes", "gpu_cards", "gpu_samples", "usage_daily", "pool_spans")
_ACCOUNT_KEYS = ("ws:gpu_round", "ws:gpu_round_at", "ws:project_slots", "ws:pool_lines", "ws:usage")

_UPSERT = """
INSERT INTO jobs (key, name, user, cluster, quota, phase, created, started, ended, updated, seen, active, data,
                  display_name, uid, cluster_display, gpus, mig, nodes)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(key) DO UPDATE SET
    name=excluded.name, user=excluded.user, cluster=excluded.cluster, quota=excluded.quota, phase=excluded.phase,
    created=excluded.created, started=excluded.started, ended=excluded.ended,
    updated=excluded.updated, seen=excluded.seen, active=excluded.active, data=excluded.data,
    display_name=excluded.display_name, uid=excluded.uid, cluster_display=excluded.cluster_display,
    gpus=excluded.gpus, mig=excluded.mig, nodes=excluded.nodes
WHERE excluded.updated IS NULL OR jobs.updated IS NULL OR excluded.updated >= jobs.updated
"""

# The columns of Run in its order. The last column is the JSON of a row without the version 5
# columns: an older panel that still has the database open keeps writing such rows.
_RUNS = """
SELECT key, name, uid, display_name, user, cluster, cluster_display, quota, gpus, mig, nodes, created, started,
       CASE WHEN active = 1 THEN NULL ELSE COALESCE(ended, started, created, 0) END, phase,
       CASE WHEN gpus IS NULL THEN data END
FROM jobs WHERE """

_ADD_CARD = """
INSERT INTO gpu_cards (node, gpu, job_key, first, last) VALUES (?,?,?,?,?)
ON CONFLICT(node, gpu) DO UPDATE SET first=MIN(first, excluded.first), last=MAX(last, excluded.last)
"""

_ADD_SAMPLE = """
INSERT OR REPLACE INTO gpu_samples (t, card, util, mem, temp, power)
SELECT ?, id, ?, ?, ?, ? FROM gpu_cards WHERE node = ? AND gpu = ?
"""

# The newest point of every step: one jump in the index for each of them, whatever lies in between. The
# comparison with the last t itself is for steps that do not divide exactly.
_STEPS = """
WITH RECURSIVE newest(t) AS (
    SELECT MAX(t) FROM history WHERE t >= :since
    UNION ALL
    SELECT (SELECT MAX(h.t) FROM history h
            WHERE h.t >= :since AND h.t < MIN(newest.t, CAST(newest.t / :step AS INTEGER) * :step))
    FROM newest WHERE newest.t IS NOT NULL
)
SELECT h.data FROM newest JOIN history h ON h.t = newest.t GROUP BY h.t ORDER BY h.t
"""


# Of a stored job. An older version may have written infinite, which no browser can read.
_JOB_JSON = json.JSONDecoder(parse_constant=lambda name: 0)


def _count(value):
    """A number of a job as SQLite can hold it. Older versions kept whatever the platform said."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    return n if abs(n) < 1 << 63 else 0


def _run_values(job):
    """What RUN_COLUMNS hold for a normalized job."""
    return (text(job.get("display_name")), text(job.get("uid")), text(job.get("cluster_display")),
            _count(job.get("gpus")), _count(job.get("mig")), _count(job.get("nodes")))


def _stored_run_values(data):
    """The same from the JSON of a stored row; one broken row must not keep the panel from starting."""
    try:
        return _run_values(_JOB_JSON.decode(data))
    except Exception:
        return _run_values({})


def _stored_job(data):
    """The job of a stored row, None when it cannot be read: one of them must not cost the others."""
    try:
        job = _JOB_JSON.decode(data)
    except Exception:
        return None
    return job if isinstance(job, dict) and job.get("name") else None


def _run(row):
    """A row of _RUNS as Run."""
    run = Run._make(row[:-1])
    if row[-1] is not None:
        run = run._replace(**dict(zip([name for name, _ in RUN_COLUMNS], _stored_run_values(row[-1]))))
    return run


class Store:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._looked = None  # when note_lending was called the last time
        self._runs = None  # (version of the database, since, [Run]) of the last statistics, see _runs_from
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self._db.row_factory = sqlite3.Row
        with self._lock:
            try:
                self._db.execute("PRAGMA journal_mode=WAL")
                self._db.execute("PRAGMA synchronous=NORMAL")
                self._create_tables()
            except BaseException:
                self._db.close()
                raise

    def _create_tables(self):
        """Create the tables, or upgrade those of an older version, in one transaction: an upgrade
        that fails half-way leaves the database as it was, and another copy of the panel that starts
        at the same moment waits for this one."""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            older = self._db.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION
            if older:
                self._migrate()
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    self._db.execute(statement)
            self._add_columns("usage_daily", USAGE_COLUMNS)
            if older:
                self._forget_pruned_days()
            self._db.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise

    def _migrate(self):
        """Version 1 keyed jobs by name only: drop that cache and let the collector refill it.

        Version 3 only added the GPU tables and version 4 the AOSS samples; the schema script
        creates them. Version 5 added RUN_COLUMNS, filled here from ``data``. They may be there
        already: an older panel that opens a newer database sets the version back to its own and
        then writes rows without them."""
        cols = [r[1] for r in self._db.execute("PRAGMA table_info(jobs)").fetchall()]
        if cols and "key" not in cols:
            self._db.execute("DROP TABLE jobs")
            self._db.execute("DELETE FROM kv WHERE k IN ('ws:watermark', 'ws:synced_at', "
                             "'ws:backfill_done', 'ws:coverage_from')")
        elif cols:
            self._add_columns("jobs", RUN_COLUMNS)
            self._fill_run_columns()

    def _add_columns(self, table, columns):
        """Add those of ``columns`` that a table of an older version does not have."""
        there = {r[1] for r in self._db.execute("PRAGMA table_info(%s)" % table).fetchall()}
        for name, kind in columns:
            if name not in there:
                self._db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, kind))

    def _fill_run_columns(self, batch=1000):
        last = 0
        while True:
            rows = self._db.execute("SELECT rowid, data FROM jobs WHERE rowid > ? ORDER BY rowid LIMIT ?",
                                    (last, batch)).fetchall()
            if not rows:
                return
            last = rows[-1][0]
            self._db.executemany(
                "UPDATE jobs SET %s WHERE rowid = ?" % ", ".join("%s = ?" % name for name, _ in RUN_COLUMNS),
                [_stored_run_values(r[1]) + (r[0],) for r in rows])

    def _forget_pruned_days(self):
        """Before version 5 prune() did not note down which days were gone. When retention_days was raised after
        it, they would pass for days on which nothing ran. What is left tells how far back they go."""
        oldest = self._db.execute(
            "SELECT MIN(t) FROM (SELECT MIN(t) AS t FROM history UNION ALL "
            "SELECT MIN(COALESCE(ended, created)) FROM jobs WHERE active = 0)").fetchone()[0]
        if oldest is not None:
            self._known_from(oldest)

    def _known_from(self, t):
        """The runs that were over before ``t`` are not there any more."""
        row = self._db.execute("SELECT v FROM kv WHERE k = 'ws:coverage_from'").fetchone()
        since = json.loads(row[0]) if row else None
        if since is not None and since < t:
            self._put_kv("ws:coverage_from", t)

    def close(self):
        with self._lock:
            self._db.close()

    @contextlib.contextmanager
    def _writing(self):
        """The connection for one transaction: all of it or, when anything fails, nothing.

        ``with self._db`` is not enough: in Python 3.9 that keeps the transaction open when the
        commit itself fails, as on a full disk, and no other copy of the panel can write any more."""
        with self._lock:
            try:
                yield self._db
                self._db.commit()
            except BaseException:
                self._db.rollback()
                raise

    def _rows(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _tuples(self, sql, args=()):
        """Like _rows with plain tuples, for queries that return thousands of rows."""
        with self._lock:
            return self._fetch(sql, args)

    def _fetch(self, sql, args=()):
        """The same with the lock held."""
        cur = self._db.cursor()
        cur.row_factory = None
        return cur.execute(sql, args).fetchall()

    # -------------------------------------------------------------- jobs

    def upsert_jobs(self, jobs, seen=None):
        """Insert or update jobs; an older ``updated`` never overwrites a newer one."""
        rows = []
        for j in jobs:
            active = 1 if j.get("phase") in ACTIVE_PHASES else 0
            rows.append((job_key(j), j["name"], j.get("user"), j.get("cluster"), j.get("quota"), j.get("phase"),
                         j.get("created"), j.get("started"), None if active else end_time(j),
                         j.get("updated"), seen, active,
                         json.dumps(j, ensure_ascii=False, sort_keys=True)) + _run_values(j))
        if not rows:
            return
        with self._writing() as db:
            self._runs = None
            db.executemany(_UPSERT, rows)

    def _jobs(self, where, args=()):
        jobs = [_stored_job(data) for data, in self._tuples("SELECT data FROM jobs WHERE " + where, args)]
        return [j for j in jobs if j is not None]

    def get_job(self, name):
        """The newest run with this name."""
        rows = self._jobs("name = ? ORDER BY created DESC LIMIT 1", (name,))
        return rows[0] if rows else None

    def get_run(self, key):
        """``(job, seen)`` for one run, where ``seen`` is when it was last listed; or None."""
        rows = self._rows("SELECT data, seen FROM jobs WHERE key = ?", (key,))
        job = _stored_job(rows[0]["data"]) if rows else None
        return (job, rows[0]["seen"]) if job else None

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

    def jobs_over_since(self, since, limit):
        """The newest ``limit`` runs that were created at or after ``since`` and are over, the last one first."""
        # The plus sign changes no value: it keeps SQLite from sorting all that are over, see ended_since.
        return self._jobs("+active = 0 AND created >= ? ORDER BY created DESC LIMIT ?", (since, limit))

    def runs_since(self, since, user=None, active=True):
        """Runs created, started or ended at or after ``since``, as :class:`Run`, oldest first.

        ``user`` limits them to one account. Active runs are always there, however long ago
        they were created, unless ``active`` is false."""
        def there(run):
            return ((run.ended or -1) >= since or (run.started or -1) >= since or (run.created or -1) >= since
                    or (active and run.ended is None))
        return [run for run in self._runs_from(since) if (user is None or run.user == user) and there(run)]

    def _runs_from(self, since):
        """What runs_since looks through: all runs that are active or did something at or after ``since``, and
        perhaps older ones.

        After every round the pages ask for several statistics at once, and to read the runs of two weeks takes
        longer than to work most of them out. So they are kept until something is written about a job, by this
        panel or by another one with the same database, or until somebody asks for older ones."""
        with self._lock:
            version = self._db.execute("PRAGMA data_version").fetchone()[0]  # changes when others write
            if self._runs is None or self._runs[0] != version or self._runs[1] > since:
                # The plus sign changes no value. Without it SQLite reads the whole table, already in the
                # order of created; with it it finds the runs of a day in the indexes, many times faster.
                rows = self._fetch(_RUNS + "active = 1 OR created >= ? OR started >= ? OR ended >= ? "
                                   "ORDER BY +created, key", (since, since, since))
                self._runs = version, since, [_run(r) for r in rows]
            return self._runs[2]

    def runs_named(self, names, user):
        """The runs of ``user`` with one of these names, as :class:`Run`."""
        names, out = sorted(names), []
        for i in range(0, len(names), 500):  # SQLite takes no more than 999 values at a time
            some = names[i:i + 500]
            out += [_run(r) for r in self._tuples(
                _RUNS + "name IN (%s) AND +user = ?" % ",".join("?" * len(some)), some + [user])]
        return out

    def ended_since(self, since, before=None, limit=500):
        """A page of the runs that ended at or after ``since``, the last one first: ``[(ended, key, job)]``.

        ``before`` is the (ended, key) at the end of the page before. That way many runs can be read
        without having all of them in memory, or the database to oneself."""
        # The plus sign keeps SQLite from looking up all that are over and sorting them, for every page again.
        where, args = "+active = 0 AND ended >= ?", [since]
        if before is not None:
            where += " AND ended <= ? AND (ended < ? OR key < ?)"
            args += [before[0], before[0], before[1]]
        return [(ended, key, _stored_job(data)) for ended, key, data in self._tuples(
            "SELECT ended, key, data FROM jobs WHERE %s ORDER BY ended DESC, key DESC LIMIT ?" % where, args + [limit])]

    def count_jobs(self):
        return self._rows("SELECT COUNT(*) AS n FROM jobs")[0]["n"]

    # ----------------------------------------------------------- history

    def add_history(self, point):
        with self._writing() as db:
            db.execute("INSERT INTO history (t, data) VALUES (?, ?)",
                       (point["t"], json.dumps(point, separators=(",", ":"))))

    def history_since(self, since):
        return [json.loads(r["data"]) for r in
                self._rows("SELECT data FROM history WHERE t >= ? ORDER BY t", (since,))]

    def history_steps(self, since, step):
        """Like history_since with one point for every ``step`` seconds, the newest there is. Two weeks have
        tens of thousands of points, and to parse them all takes seconds."""
        return [json.loads(data) for data, in self._tuples(_STEPS, {"since": since, "step": step})]

    # ------------------------------------------------------------ events

    def add_event(self, t, level, kind, title, body="", job=None, dedupe=None):
        """Insert an event; returns its id, or None if ``dedupe`` was already used."""
        with self._writing() as db:
            cur = db.execute("INSERT OR IGNORE INTO events (t, level, kind, title, body, job, dedupe) "
                             "VALUES (?,?,?,?,?,?,?)", (t, level, kind, title, body, job, dedupe))
        return cur.lastrowid if cur.rowcount else None

    def was_told(self, name):
        """Whether there is an event with a dedupe key that begins with ``name``."""
        return bool(self._rows("SELECT 1 FROM events WHERE dedupe >= ? AND dedupe < ? LIMIT 1",
                               (name, name + "\uffff")))

    @staticmethod
    def _event(r):
        return {"id": r["id"], "t": r["t"], "level": r["level"], "kind": r["kind"],
                "title": r["title"], "body": r["body"], "job": r["job"]}

    def events_after(self, after_id=0, limit=100, runs=True):
        """The events newer than ``after_id``, oldest first. ``runs``: with those about what happened to a run of mine,
        which are nearly all of them."""
        rows = self._rows("SELECT * FROM events WHERE id > ?%s ORDER BY id LIMIT ?" % ("" if runs else _NO_RUNS),
                          (after_id, limit))
        return [self._event(r) for r in rows]

    def events_before(self, before_id, limit=100, runs=True):
        """The same for those older than ``before_id``, newest first."""
        rows = self._rows("SELECT * FROM events WHERE id < ?%s ORDER BY id DESC LIMIT ?" % ("" if runs else _NO_RUNS),
                          (before_id, limit))
        return [self._event(r) for r in rows]

    def recent_events(self, limit=50):
        rows = self._rows("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        return [self._event(r) for r in rows]

    def job_events(self, name):
        """The events about jobs with this name, oldest first."""
        return [self._event(r) for r in self._rows("SELECT * FROM events WHERE job = ? ORDER BY id", (name,))]

    def last_event_id(self):
        rows = self._rows("SELECT MAX(id) AS m FROM events")
        return rows[0]["m"] or 0

    # --------------------------------------------------------------- afs

    def add_afs_sample(self, t, used_bytes, quota_bytes):
        with self._writing() as db:
            db.execute("INSERT INTO afs_samples (t, used_bytes, quota_bytes) VALUES (?,?,?)",
                       (t, used_bytes, quota_bytes))

    def afs_samples_since(self, since):
        return [(r["t"], r["used_bytes"]) for r in
                self._rows("SELECT t, used_bytes FROM afs_samples WHERE t >= ? ORDER BY t", (since,))]

    def clear_afs_samples(self):
        """Forget usage samples (used when the AFS volume or directory changes)."""
        with self._writing() as db:
            db.execute("DELETE FROM afs_samples")

    # -------------------------------------------------------------- aoss

    def add_aoss_sample(self, t, bucket, total_bytes, objects, truncated):
        """Totals of one good scan of a bucket (``bucket`` is the configured bucket spec)."""
        with self._writing() as db:
            db.execute("INSERT INTO aoss_samples (t, bucket, bytes, objects, truncated) VALUES (?,?,?,?,?)",
                       (t, bucket, total_bytes, objects, 1 if truncated else 0))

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
        with self._writing():
            self._put_kv(key, value)

    def _put_kv(self, key, value):
        self._db.execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                         (key, json.dumps(value)))

    # --------------------------------------------------------------- gpu

    def add_gpu_round(self, t, nodes, point, samples, info):
        """Save a finished round: the record of each sampled node (add_gpu_nodes), the point of the
        trend (add_gpu_point), the reading of each card (add_gpu_samples) and the figures of the
        round itself. All of it or nothing: the pages compare these with each other."""
        with self._writing():
            self._put_gpu_nodes(t, nodes)
            self._put_gpu_point(point)
            self._put_gpu_samples(t, samples)
            self._put_kv("ws:gpu_round", info)

    def add_gpu_point(self, point):
        """One averaged GPU sample of all my nodes (the trend)."""
        with self._writing():
            self._put_gpu_point(point)

    def _put_gpu_point(self, point):
        self._db.execute("INSERT INTO gpu_history (t, data) VALUES (?, ?)",
                         (point["t"], json.dumps(point, separators=(",", ":"))))

    def gpu_history_since(self, since):
        return [json.loads(r["data"]) for r in
                self._rows("SELECT data FROM gpu_history WHERE t >= ? ORDER BY t", (since,))]

    def add_gpu_nodes(self, t, nodes):
        """Latest record of each sampled node; kept only for a short time (see prune)."""
        with self._writing():
            self._put_gpu_nodes(t, nodes)

    def _put_gpu_nodes(self, t, nodes):
        self._db.executemany("INSERT INTO gpu_nodes (t, node, data) VALUES (?, ?, ?)", [
            (t, n["key"], json.dumps(n, ensure_ascii=False, separators=(",", ":"))) for n in nodes])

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

    def add_gpu_samples(self, t, rows):
        """One reading per card: ``(node, gpu, job_key, util, mem, temp, power)``.

        ``node`` is gpu.node_key (run and worker), ``mem`` percent of the card's memory. A second
        reading of a card at the same ``t`` replaces the first."""
        with self._writing():
            self._put_gpu_samples(t, list(rows))

    def _put_gpu_samples(self, t, rows):
        self._db.executemany(_ADD_CARD, [(r[0], r[1], r[2], t, t) for r in rows])
        self._db.executemany(_ADD_SAMPLE, [(t, r1(r[3]), r1(r[4]), r1(r[5]), r1(r[6]), r[0], r[1])
                                           for r in rows])

    def gpu_samples_since(self, since, job_key=None):
        """``[(t, node, gpu, job_key, util, mem, temp, power)]``, ordered by node, gpu and t."""
        # CROSS JOIN keeps SQLite from starting with the samples: card by card, both tables are
        # read in the order asked for, without a sort.
        sql = ("SELECT s.t, s.util, s.mem, s.temp, s.power, c.id, c.node, c.gpu, c.job_key "
               "FROM gpu_cards c CROSS JOIN gpu_samples s ON s.card = c.id WHERE c.last >= ? AND s.t >= ?")
        args = [since, since]
        if job_key is not None:
            sql += " AND c.job_key = ?"
            args.append(job_key)
        out, card, names = [], None, None
        for t, util, mem, temp, power, cid, node, gpu, key in self._tuples(
                sql + " ORDER BY c.node, c.gpu, s.t", args):
            if cid != card:
                card, names = cid, (node, gpu, key)  # one copy of the names for all rows of a card
            out.append((t,) + names + (util, mem, temp, power))
        return out

    def gpu_use_since(self, since):
        """``{run key: (sum of the utilisations, readings)}`` of the samples from ``since`` on. Added up by SQLite:
        this is asked for every list of runs, and the samples of two weeks are many."""
        out = {}
        # By card, as they are read. To give them by run SQLite would have to sort all the samples first.
        for key, total, n in self._tuples(
                "SELECT c.job_key, SUM(s.util), COUNT(s.util) FROM gpu_cards c CROSS JOIN gpu_samples s ON s.card = c.id "
                "WHERE c.last >= ? AND s.t >= ? GROUP BY c.id", (since, since)):
            if n:
                before = out.get(key, (0, 0))
                out[key] = before[0] + total, before[1] + n
        return out

    # ------------------------------------------------------------- usage

    def upsert_usage(self, rows, whole_days=False):
        """Write daily usage: dicts with USAGE_FIELDS, one per day and project ("" = all of mine).

        A row replaces the one with the same day and project. ``whole_days`` says that ``rows`` are
        all there is for their days, and drops the others of those days: when the project rules
        change, a project that no longer exists must not stay beside the one that has its runs now."""
        rows = [tuple(r.get(f) for f in USAGE_FIELDS) for r in rows]
        if not rows:
            return
        with self._writing() as db:
            if whole_days:
                db.executemany("DELETE FROM usage_daily WHERE day = ?", [(d,) for d in {r[0] for r in rows}])
            db.executemany("INSERT OR REPLACE INTO usage_daily (%s) VALUES (%s)" % (
                ", ".join(USAGE_FIELDS), ",".join("?" * len(USAGE_FIELDS))), rows)
            # Counted in days that have rows. By the date, a clock that is years ahead for a moment
            # would cost the whole history.
            db.execute("DELETE FROM usage_daily WHERE day < (SELECT MIN(day) FROM (SELECT DISTINCT day "
                       "FROM usage_daily ORDER BY day DESC LIMIT ?))", (USAGE_KEEP_DAYS + 1,))

    def usage_since(self, day):
        """Daily usage of ``day`` ("2026-12-21") and later, ordered by day and project."""
        return [dict(r) for r in self._rows("SELECT %s FROM usage_daily WHERE day >= ? ORDER BY day, project"
                                            % ", ".join(USAGE_FIELDS), (day,))]

    # -------------------------------------------------------------- pool

    def note_lending(self, pool, now):
        """Note down which of my nodes work for another line at ``now``: ``pool`` is the block of pool.read_pool,
        or None. Called in every round of the collector. What was noted then tells better than the files since
        when a node does so, and is put into the block.

        There is one row per node, line and stretch of time, and a round in which nothing changes writes
        nothing. Only every few minutes the rows that go on are given the time: when the panel is closed,
        that is how far they are known."""
        with self._lock:
            news = self._lending_news(pool, now)
        if any(news):
            with self._writing() as db:
                db.execute("BEGIN IMMEDIATE")  # another copy of the panel may be noting the same: look again
                over, new, _ = self._lending_news(pool, now)
                db.executemany("UPDATE pool_spans SET open = 0, last = ? WHERE id = ?",
                               [(end, span) for span, end in over.items()])
                db.execute("UPDATE pool_spans SET first = MIN(first, ?), last = ? WHERE open = 1", (now, now))
                self._put_spans([span + (now, 1) for span in new])
                db.execute("DELETE FROM pool_spans WHERE open = 0 AND (last <= first "
                           "OR id <= (SELECT MAX(id) FROM pool_spans) - ?)", (MAX_POOL_SPANS,))
        self._looked = now
        tell_since(pool, {(job, line): first for job, line, first in self._tuples(
            "SELECT job, line, first FROM pool_spans WHERE open = 1")})

    def _lending_news(self, pool, now):
        """What pool.follow says, with the lock held. A file can name any job: only those that run are noted."""
        db, running = self._db, "SELECT name FROM jobs WHERE active = 1"
        names = {r[0] for r in db.execute(running)}
        lent = {span: since for span, since in lent_now(pool).items() if span == READING or span[0] in names}
        before = dict(db.execute("SELECT job, MAX(last) FROM pool_spans WHERE open = 0 AND job IN (%s) GROUP BY job"
                                 % running))
        spans = [Span(*r) for r in db.execute("SELECT * FROM pool_spans WHERE open = 1")]
        return follow(spans, lent, self._looked, before, now)

    def add_lending(self, spans):
        """Add what was lent while nobody looked: rows of (job, owner, line, first, last, open), see pool.Span. One
        that begins where the same was seen last goes on from there. Whatever else was open ended then."""
        with self._writing() as db:
            rows = db.execute("SELECT id, job, owner, line, last FROM pool_spans WHERE open = 1").fetchall()
            seen, new = {tuple(r[1:4]): (r[0], r[4]) for r in rows}, []
            db.execute("UPDATE pool_spans SET open = 0 WHERE open = 1")
            for span in spans:
                old, last = seen.get(span[:3], (None, 0))
                if span[3] <= last:
                    db.execute("UPDATE pool_spans SET last = ?, open = ? WHERE id = ?", span[4:] + (old,))
                else:
                    new.append(span)
            self._put_spans(new)

    def _put_spans(self, spans):
        self._db.executemany("INSERT INTO pool_spans (job, owner, line, first, last, open) VALUES (?,?,?,?,?,?)", spans)

    def lending_since(self, since):
        """``(start, [Span])``: what was lent at or after ``since``, and when these records begin, or None."""
        spans = [Span(*r) for r in self._tuples(
            "SELECT * FROM pool_spans WHERE open = 1 OR last >= ? ORDER BY id", (since,))]
        return self._tuples("SELECT MIN(first) FROM pool_spans WHERE job = ?", READING[:1])[0][0], spans

    # ----------------------------------------------------------- upkeep

    def prune(self, cutoff, detail_cutoff=None):
        """Drop data older than ``cutoff``; per-node GPU rows older than ``detail_cutoff`` too.

        The daily usage is kept much longer; upsert_usage drops its oldest days. The days whose runs
        go are no longer known from then on, also when retention_days is raised again later."""
        with self._writing() as db:
            self._runs = None
            db.execute("DELETE FROM jobs WHERE active = 0 AND COALESCE(ended, created, 0) < ?", (cutoff,))
            self._known_from(cutoff)
            for table in ("history", "events", "afs_samples", "gpu_history", "aoss_samples", "gpu_samples"):
                db.execute("DELETE FROM %s WHERE t < ?" % table, (cutoff,))
            db.execute("DELETE FROM gpu_nodes WHERE t < ?",
                       (cutoff if detail_cutoff is None else max(cutoff, detail_cutoff),))
            for table in ("gpu_cards", "pool_spans"):
                db.execute("DELETE FROM %s WHERE last < ?" % table, (cutoff,))

    def reset_gpu_data(self):
        """Drop what belongs to one account (used when the account changes): the GPU figures of
        the previous account's nodes, its daily usage and what is remembered about its projects."""
        with self._writing() as db:
            for table in _ACCOUNT_TABLES:
                db.execute("DELETE FROM %s" % table)
            db.executemany("DELETE FROM kv WHERE k = ?", [(k,) for k in _ACCOUNT_KEYS])
        self._looked = None

    def reset_workspace_data(self):
        """Drop cached jobs and samples (used when the workspace changes)."""
        with self._writing() as db:
            self._runs = None
            for table in ("jobs", "history", "afs_samples") + _ACCOUNT_TABLES:
                db.execute("DELETE FROM %s" % table)
            db.execute("DELETE FROM kv WHERE k LIKE 'ws:%'")
        self._looked = None
