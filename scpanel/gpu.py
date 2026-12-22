"""GPU figures of my running nodes, read with nvidia-smi over a read-only exec.

``parse_smi`` turns the text printed by the constant query (sco.GPU_QUERY_SCRIPT) into
per-GPU figures. ``GpuSampler`` decides which of my nodes to sample in each round, runs
the queries with limited concurrency, remembers the results and keeps a trend in the
database. Nothing here builds a command: sco.Sco.gpu_query is the only way to exec.
"""

import concurrent.futures as cf
import hashlib
import logging
import math
import os
import re
import socket
import threading
import time

from . import model
from .sco import (DEFAULT_TIMEOUT, EXEC_ABORT_WAIT, EXEC_EXIT_WAIT, MARK_APPS, MARK_GPU, MARK_NO_SMI,
                  MAX_CONCURRENCY, UNSUPPORTED_TTY, WORKER_NAME_RE, ScoError, tty_supported)

log = logging.getLogger("scpanel.gpu")

# A GPU counts as "low" below this utilisation, and as "possibly idle" when it is low and
# its memory is mostly free in IDLE_STREAK samples in a row. Whether a card is at rest, which
# the pages show and the notices tell, is up to analytics.standing.
LOW_UTIL_PCT = 5.0
IDLE_MEM_PCT = 10.0
IDLE_STREAK = 2
SETTLE_S = 900            # a job that started less than this ago is still loading: analytics.standing
IDLE_TITLE = "有卡没在算"
LONG_REST_S = 12 * 3600   # less than the samples go back at the least, which is a day
MAX_MISSED = 256          # nodes that could not be read, as the snapshot names them
MANUAL_MIN_INTERVAL = 60
# Per-node rows in the database are kept this long; the averaged trend follows retention_days.
DETAIL_RETENTION = 6 * 3600
MIN_FRESH = 900
HOUR = 3600.0
# A running round refreshes its mark in ws:gpu_round_at after every get-workers call and when
# each node starts and ends. Another copy of the panel takes a mark as abandoned once the
# process that wrote it is gone, or once it has not been refreshed for the slowest single
# step plus this grace.
MARK_GRACE = 60
# get-workers is an ordinary sco call and shares sco's MAX_CONCURRENCY slots with the data
# collection: a round lists workers at most this many at a time, so one slot stays free for it.
LIST_CONCURRENCY = max(1, MAX_CONCURRENCY - 1)
# Errors that every other node of the round would hit as well: the round stops at the first one.
ABORT_KINDS = ("auth", "rate_limited", "not_installed")
# A worker whose RESOURCE column says it has no accelerator (a CPU role of a job) is never sampled.
_NO_ACCELERATOR_RE = re.compile(r"加速芯片\s*[:：]\s*0(?![0-9])")
_WORKER_NUMBER_RE = re.compile(r"-worker-(\d{1,6})$")

ERROR_LABELS = {
    "timeout": "超时",
    "auth": "认证失败",
    "login": "登录容器失败",
    "no_nvidia_smi": "容器里没有 nvidia-smi",
    "smi_error": "nvidia-smi 出错",
    "parse": "输出无法解析",
    "not_found": "任务或节点已不存在",
    "rate_limited": "请求过于频繁",
    "not_installed": "找不到 sco",
    "unsupported": "本平台不支持",
    "workers": "取 worker 列表失败",
    "server": "其他错误",
}

_MISSING = ("", "n/a", "[n/a]", "not supported", "[not supported]", "unknown error", "[unknown error]",
            "[insufficient permissions]", "insufficient permissions", "[gpu is lost]")


def _number(text):
    """A field of nvidia-smi's CSV output -> float, or None when the value is missing."""
    s = (text or "").strip()
    if s.lower() in _MISSING or s.startswith("["):
        return None
    for unit in (" MiB", " W", " %", "MiB", "W", "%"):
        if s.endswith(unit):
            s = s[:-len(unit)].strip()
            break
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _mean(values):
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def _last(values):
    for v in reversed(values):
        if v is not None:
            return v
    return None


def r1(x):
    return None if x is None else round(float(x), 1)


def short_name(name):
    """``NVIDIA H100 80GB HBM3`` -> ``H100 80GB HBM3``."""
    name = " ".join((name or "").split())
    return name[7:] if name.upper().startswith("NVIDIA ") else name


def _gpu_row(line):
    """One row of the GPU query: index, name, uuid, then seven numbers. None if it is not one."""
    raw = line.split(",")
    parts = [p.strip() for p in raw]
    if len(parts) < 10 or not parts[0].isdigit():
        return None
    nums = [_number(p) for p in parts[-7:]]
    return {
        "index": int(parts[0]),
        "name": short_name(",".join(raw[1:len(raw) - 8])),
        "uuid": parts[-8],
        "util": nums[0], "mem_util": nums[1], "mem_used": nums[2], "mem_total": nums[3],
        "temp": nums[4], "power": nums[5], "power_limit": nums[6],
    }


def _app_row(line):
    parts = [p.strip() for p in line.split(",")]
    if len(parts) != 3 or not parts[0]:
        return None
    pid = parts[1]
    if not pid.isdigit():
        return None
    return {"uuid": parts[0], "pid": int(pid), "mem": _number(parts[2])}


def parse_smi(section):
    """Text between the markers -> ``{"gpus": [...], "procs": [...], "samples": n}``.

    Several readings of each GPU are averaged (utilisation, memory bandwidth, power); memory
    in use, temperature and the power limit take the last reading. Raises ScoError with kind
    ``no_nvidia_smi`` (the container has no nvidia-smi), ``smi_error`` (it printed no GPU rows)
    or ``parse`` (the output does not have the expected sections).
    """
    mode = None
    readings, apps, other = {}, [], []
    order = []
    for raw in (section or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == MARK_NO_SMI:
            raise ScoError("no_nvidia_smi", "容器里没有 nvidia-smi")
        if line == MARK_GPU:
            mode = "gpu"
            continue
        if line == MARK_APPS:
            mode = "apps"
            continue
        if mode == "gpu":
            row = _gpu_row(line)
            if row is None:
                other.append(line)
                continue
            key = row["uuid"] or str(row["index"])
            if key not in readings:
                readings[key] = []
                order.append(key)
            readings[key].append(row)
        elif mode == "apps":
            row = _app_row(line)
            if row is not None:
                apps.append(row)
    if mode is None:
        raise ScoError("parse", "输出里没有显卡数据段")
    if not readings:
        detail = other[0] if other else "nvidia-smi 没有返回显卡数据"
        raise ScoError("smi_error", detail[:200])

    gpus, by_uuid = [], {}
    for key in order:
        rows = readings[key]
        used, total = _last([r["mem_used"] for r in rows]), _last([r["mem_total"] for r in rows])
        g = {
            "index": rows[-1]["index"],
            "name": rows[-1]["name"],
            "util": r1(_mean([r["util"] for r in rows])),
            "mem_util": r1(_mean([r["mem_util"] for r in rows])),
            "mem_used_mib": used,
            "mem_total_mib": total,
            "mem_pct": r1(100.0 * used / total) if used is not None and total else None,
            "temp_c": _last([r["temp"] for r in rows]),
            "power_w": r1(_mean([r["power"] for r in rows])),
            "power_limit_w": _last([r["power_limit"] for r in rows]),
            "readings": len(rows),
            "procs": 0,
            "proc_mem_mib": 0.0,
        }
        gpus.append(g)
        by_uuid[key] = g
    procs = []
    for a in apps:
        g = by_uuid.get(a["uuid"])
        if g is not None:
            g["procs"] += 1
            g["proc_mem_mib"] += a["mem"] or 0.0
        procs.append({"gpu": g["index"] if g is not None else None, "pid": a["pid"], "mem_mib": a["mem"]})
    gpus.sort(key=lambda g: g["index"])
    for g in gpus:
        g["proc_mem_mib"] = r1(g["proc_mem_mib"])
    return {"gpus": gpus, "procs": procs, "samples": max(len(v) for v in readings.values())}


# ------------------------------------------------------------------ summaries

def is_low(g):
    return g.get("util") is not None and g["util"] < LOW_UTIL_PCT


def idle_candidate(g):
    return is_low(g) and g.get("mem_pct") is not None and g["mem_pct"] < IDLE_MEM_PCT


def node_key(job_key, worker):
    return "%s|%s" % (job_key, worker)


def _node_name(job, worker):
    """"第 2 个节点" for a worker of a job that has several, else nothing."""
    number, nodes = _WORKER_NUMBER_RE.search(worker), sum(n for _, n in model.node_gpu_pairs(job))
    return "第 %d 个节点" % (int(number.group(1)) + 1) if number and nodes > 1 else ""


def rest_text(job, cards, now):
    """Which cards of a job do not compute, and for how long: "rm-7b 的第 2 张卡占着显存没在算，已经 2 小时".

    ``cards``: ``[(worker, index of the card, analytics.Standing)]``, at least one."""
    from .analytics import span_text  # that module needs this one
    workers = {worker for worker, _, _ in cards}
    node = _node_name(job, cards[0][0]) if len(workers) == 1 else ""
    which = ("%d 张卡" % len(cards) if len(cards) > 1 else
             "第 %d 张卡" % (cards[0][1] + 1) if (job.get("gpus") or 0) > 1 else "卡")
    held, begun = sum(1 for _, _, s in cards if s.state == "stall"), min(s.low_since for _, _, s in cards)
    what = "空着" if not held else "占着显存没在算" if held == len(cards) else "没在算，其中 %d 张占着显存" % held
    first = [s for _, _, s in cards if s.low_since == begun]
    return "%s %s的%s%s，%s%s %s" % (
        job.get("display_name") or job["name"], node, " " + which if which[0].isdigit() else which, what,
        "" if len(first) == len(cards) else "最久的", "至少" if any(s.longer for s in first) else "已经",
        span_text(max(1.0, (now - begun) / 60.0)))


def summarize(nodes):
    """Averages over the latest good sample of each node in ``nodes``."""
    gpus = [g for n in nodes for g in (n.get("gpus") or [])]
    util = [g["util"] for g in gpus if g.get("util") is not None]
    mem = [g["mem_pct"] for g in gpus if g.get("mem_pct") is not None]
    mem_util = [g["mem_util"] for g in gpus if g.get("mem_util") is not None]
    power = [g["power_w"] for g in gpus if g.get("power_w") is not None]
    temps = [g["temp_c"] for g in gpus if g.get("temp_c") is not None]
    times = [n["sampled_at"] for n in nodes if n.get("sampled_at")]
    models = {}
    for g in gpus:
        if g.get("name"):
            models[g["name"]] = models.get(g["name"], 0) + 1
    return {
        "nodes": len([n for n in nodes if n.get("gpus")]),
        "gpus": len(gpus),
        "avg_util": r1(_mean(util)),
        "avg_mem_pct": r1(_mean(mem)),
        "avg_mem_util": r1(_mean(mem_util)),
        "low_gpus": sum(1 for g in gpus if is_low(g)),
        "idle_gpus": sum(1 for g in gpus if g.get("maybe_idle")),
        "power_w": r1(sum(power)) if power else None,
        "temp_max": max(temps) if temps else None,
        "newest_at": max(times) if times else None,
        "oldest_at": min(times) if times else None,
        "models": [{"name": k, "gpus": v} for k, v in sorted(models.items(), key=lambda kv: (-kv[1], kv[0]))],
    }


def trend_point(t, summary):
    return {"t": t, "util": summary["avg_util"], "mem_pct": summary["avg_mem_pct"],
            "mem_util": summary["avg_mem_util"], "gpus": summary["gpus"], "nodes": summary["nodes"],
            "low": summary["low_gpus"], "idle": summary["idle_gpus"]}


def card_samples(records):
    """The reading of every card in the good ones of ``records``, as rows for store.add_gpu_samples."""
    return [(r["key"], g["index"], r["job_key"], g.get("util"), g.get("mem_pct"), g.get("temp_c"), g.get("power_w"))
            for r in records if r["ok"] for g in r["gpus"]]


def downsample(points, max_points=600):
    """Bucket flat trend points by time into at most ``max_points`` averages."""
    if len(points) <= max_points:
        return list(points)
    t0, t1 = points[0]["t"], points[-1]["t"]
    width = (t1 - t0) / float(max_points) or 1.0
    buckets = {}
    for p in points:
        buckets.setdefault(min(int((p["t"] - t0) / width), max_points - 1), []).append(p)
    out = []
    for idx in sorted(buckets):
        group = buckets[idx]
        row = {"t": r1(sum(p["t"] for p in group) / len(group))}
        for k in ("util", "mem_pct", "mem_util", "gpus", "nodes", "low", "idle"):
            row[k] = r1(_mean([p.get(k) for p in group]))
        out.append(row)
    return out


def _node_gpus_per_worker(job):
    """GPUs each worker of ``job`` should have (the most common per-node count)."""
    pairs = model.node_gpu_pairs(job)
    if not pairs:
        return 0
    return max(pairs, key=lambda p: (p[1], p[0]))[0]


def has_accelerators(job):
    """Whether any worker of ``job`` has GPUs or MIG slices (CPU-only jobs are never sampled)."""
    return any(g > 0 for g, _ in model.node_gpu_pairs(job)) or bool(job.get("mig"))


def _host_id():
    """This computer, as a short digest of its host name (marks store this, not the name)."""
    try:
        name = socket.gethostname()
    except OSError:
        return ""
    return hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()[:16] if name else ""


_HOST = _host_id()


def _mark_start(mark):
    """When the round of a ``ws:gpu_round_at`` mark started (a bare number in early builds)."""
    if isinstance(mark, dict):
        mark = mark.get("t")
    return mark if isinstance(mark, (int, float)) and not isinstance(mark, bool) else None


def _pid_gone(pid, host):
    """True only when ``pid`` on ``host`` is known to have ended (checked on this computer only)."""
    if os.name != "posix" or not host or host != _HOST or not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False  # it exists but belongs to someone else
    return False


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _round_length(info, typical=True):
    """How long a saved round took, or 0.

    ``duration_s`` is measured with time.monotonic(), so a computer that slept during the
    round does not make it look hours long; rounds saved without it fall back to the wall
    clock. With ``typical``, ``length_s`` comes first: the length to plan with, which for a
    round that ended early (authentication or rate-limit error) is the last full round's."""
    keys = ("length_s", "duration_s") if typical else ("duration_s",)
    for k in keys:
        if _num(info.get(k)):
            return max(0.0, float(info[k]))
    a, b = info.get("started_at"), info.get("finished_at")
    return max(0.0, b - a) if _num(a) and _num(b) else 0.0


class _RoundAbort:
    """Set by the first error of a round that every other call would hit as well."""

    def __init__(self):
        self._lock = threading.Lock()
        self._event = threading.Event()
        self.kind = None

    def set(self, kind):
        with self._lock:
            if self.kind is None:
                self.kind = kind
            self._event.set()

    def is_set(self):
        return self._event.is_set()


# -------------------------------------------------------------------- sampler

class GpuSampler:
    """Samples GPU figures of my running nodes in rounds.

    Each round takes the nodes whose last attempt is oldest (never-sampled first), at most
    ``gpu.max_nodes`` of them, so that every node gets its turn when there are more nodes
    than one round may take. Worker names come from ``get-workers`` and are cached per run
    (job name and uid); a round calls ``get-workers`` at most ``gpu.max_nodes`` times. The
    queries run ``gpu.concurrency`` at a time; any failure is recorded with its kind on that
    node and does not touch other data sources. An authentication, rate-limit or missing-sco
    error ends the round early, since every other call of the round would fail the same way.
    """

    def __init__(self, cfg_store, store, sco, clock=time.time, emit=None, supported=None,
                 on_round=None, monotonic=time.monotonic):
        self.cfg_store = cfg_store
        self.store = store
        self.sco = sco
        self.clock = clock
        # Round lengths are measured with this clock, which does not count time asleep.
        self.monotonic = monotonic
        self.emit = emit
        self.on_round = on_round
        self.supported = tty_supported() if supported is None else bool(supported)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._running = False
        self._gen = 0
        self.reset()

    def reset(self, forget_saved=False):
        """Forget everything (used when the workspace or the account changes).

        ``forget_saved`` also drops the saved summary of the last round, which belongs to the
        previous account."""
        with self._lock:
            # A round that is running now belongs to what was forgotten: it sees the new
            # generation and drops its results instead of saving them (it saves under this
            # lock, so it is either saved before the reset or not at all).
            self._gen += 1
            if forget_saved:
                try:
                    self.store.kv_set("ws:gpu_round", None)
                    self.store.kv_set("ws:gpu_round_at", None)
                except Exception:
                    log.exception("cannot clear the saved GPU round")
            self._ctx = None
            self._jobs = {}          # job key -> my running job
            self._jobs_ready = False
            self._workers = {}       # job key -> {"at", "all", "running"}
            self._nodes = {}         # node key -> latest record
            self._attempted = {}     # node key or job key -> time of the last attempt
            self._round = None
            self._own_start = None
            self._own_t0 = None
            self._last_start = None
            self._manual_at = None
            self._manual_pending = False
            self._loaded = False

    # ------------------------------------------------------------ lifecycle

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="gpu-sampler", daemon=True)
            self._thread.start()

    def stop(self, join=True):
        """Stop sampling: queued queries are dropped; ``join`` waits briefly for the thread."""
        self._stop.set()
        self._wake.set()
        if join and self._thread is not None:
            self._thread.join(timeout=2)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:
                log.exception("GPU sampling round failed")
            self._wake.wait(timeout=10)
            self._wake.clear()

    def _tick(self):
        cfg = self.cfg_store.get()
        if self.unavailable(cfg) is not None:
            return
        with self._lock:
            manual, self._manual_pending = self._manual_pending, False
            ready = self._jobs_ready
        if not ready:
            return
        now = self.clock()
        if self._round_elsewhere(cfg, now):
            return
        if manual or self._due(cfg, now):
            self.run_round(manual=manual)

    def _sync_other(self, cfg, now):
        """Look at the round mark of another copy of the panel on this data directory.

        Returns (state, floor): ``state`` as in _other_round; when that copy finished a round
        newer than this sampler's last one, its results are loaded (instead of sampling the
        same nodes again) and ``floor`` is one interval after its start."""
        try:
            mark = self.store.kv_get("ws:gpu_round_at")
        except Exception:
            log.exception("cannot read the GPU round mark")
            return None, None
        state = self._other_round(cfg, now, mark)
        other = _mark_start(mark)
        if state == "done" and (self._last_start is None or other > self._last_start):
            self._load_from_store(cfg, now, force=True)
            return state, other + cfg["gpu"]["interval_seconds"]
        return state, None

    def _due(self, cfg, now):
        state, floor = self._sync_other(cfg, now)
        if state == "running":
            return False  # still sampling there: never two rounds over the same nodes
        due = self._due_at(cfg)
        if floor is not None:
            due = floor if due is None else max(due, floor)
        return due is None or now >= due

    def _due_at(self, cfg):
        """When the next scheduled round may start, or None before the first round.

        One interval after the last round started, and, when that round took longer than half
        an interval, at least half an interval after it ended: a long round is followed by a
        pause, not by the next round straight away. The length is the round's own monotonic
        duration, so a round the computer slept through is not followed by an extra pause."""
        interval = cfg["gpu"]["interval_seconds"]
        with self._lock:
            start, last = self._last_start, self._round
        if start is None:
            return None
        due = start + interval
        if isinstance(last, dict) and last.get("started_at") == start and _num(last.get("finished_at")) \
                and _round_length(last, typical=False) > interval / 2.0:
            due = max(due, last["finished_at"] + interval / 2.0)
        return due

    def _steps(self, cfg):
        """The longest single steps of a round: (one exec, one get-workers call that may first
        wait for a free slot)."""
        exec_step = cfg["gpu"]["timeout_seconds"] + EXEC_EXIT_WAIT + EXEC_ABORT_WAIT + 5
        list_step = 2 * (getattr(self.sco, "timeout", None) or DEFAULT_TIMEOUT)
        return exec_step, list_step

    def mark_limit(self, cfg):
        """How long a round mark may go without a refresh before it counts as abandoned: the
        slowest single step of a round plus MARK_GRACE."""
        return max(self._steps(cfg)) + MARK_GRACE

    def round_cap(self, cfg):
        """The longest a round can take with these settings: every one of ``max_nodes`` nodes
        timing out and every allowed get-workers call taking its full time."""
        g = cfg["gpu"]
        exec_step, list_step = self._steps(cfg)
        n = g["max_nodes"]
        # The first get-workers call runs alone, the others LIST_CONCURRENCY at a time.
        return (math.ceil(n / float(max(1, g["concurrency"]))) * exec_step
                + (1 + math.ceil((n - 1) / float(LIST_CONCURRENCY))) * list_step)

    def _other_round(self, cfg, now, mark):
        """What the round of another copy's ``mark`` is doing: None (no mark, or the mark is
        this sampler's own), "running", "done" (it was saved in ``ws:gpu_round``) or "gone".

        A gone round was left unfinished by a copy that was killed, crashed or hangs: its
        process no longer exists, or it has not refreshed the mark within mark_limit. Its
        mark is taken back here, so nobody waits for it any longer.
        """
        start = _mark_start(mark)
        if start is None or start == self._own_start:
            return None
        try:
            saved = self.store.kv_get("ws:gpu_round")
        except Exception:
            log.exception("cannot read the saved GPU round")
            return None
        done = saved.get("started_at") if isinstance(saved, dict) else None
        if done is not None and done >= start:
            return "done"
        info = mark if isinstance(mark, dict) else {}
        alive = info.get("alive") if isinstance(info.get("alive"), (int, float)) else start
        if not _pid_gone(info.get("pid"), info.get("host")) and now - alive < self.mark_limit(cfg):
            return "running"
        log.info("a GPU round left unfinished by another copy of the panel is no longer waited for")
        self._forget_unfinished(start)
        return "gone"

    def _round_elsewhere(self, cfg, now, mark=None):
        """True while another copy of the panel on this data directory runs a round.

        That copy records the start of a round in ``ws:gpu_round_at`` (with its process id and
        the time of its latest step) and the finished round in ``ws:gpu_round``; a start newer
        than the last finished round means the round is still going, unless that copy is
        gone (see _other_round).
        """
        try:
            if mark is None:
                mark = self.store.kv_get("ws:gpu_round_at")
        except Exception:
            log.exception("cannot read the GPU round mark")
            return False
        return self._other_round(cfg, now, mark) == "running"

    # -------------------------------------------------------------- inputs

    def unavailable(self, cfg):
        """Why no sampling happens now (a short code), or None."""
        if not self.supported:
            return "unsupported"
        if not cfg["gpu"]["enabled"]:
            return "disabled"
        if not cfg["workspace"]:
            return "no_workspace"
        if not cfg["user_name"]:
            return "no_user"
        return None

    def update_jobs(self, cfg, jobs, now):
        """My running jobs as of the latest collection round."""
        ctx = (cfg["workspace"], cfg["user_name"])
        if self._ctx is not None and self._ctx != ctx:
            self.reset()
        with self._lock:
            self._ctx = ctx
            current = {}
            for j in jobs:
                if j.get("phase") == "running" and cfg["user_name"] and j.get("user") == cfg["user_name"]:
                    current[model.job_key(j)] = j
            self._jobs = current
            for key in [k for k in self._workers if k not in current]:
                del self._workers[key]
            for nk in [k for k in self._nodes if k.split("|", 1)[0] not in current]:
                del self._nodes[nk]
            for k in [k for k in self._attempted if k.split("|", 1)[0] not in current]:
                del self._attempted[k]
            self._jobs_ready = True
        self._load_from_store(cfg, now)

    def _period(self, cfg, took=0):
        """Seconds between the starts of two scheduled rounds: max(interval, round length +
        interval / 2) (see _due_at). The round length is the last round's (its ``length_s``,
        see _round_length), or the running round's if it has gone on longer, or ``took`` if
        that is larger. Lengths are monotonic and capped at round_cap, so a computer that
        slept during a round does not stretch the period."""
        interval = cfg["gpu"]["interval_seconds"]
        with self._lock:
            took = max(took, _round_length(self._round or {}))
            if self._running and self._own_t0 is not None:
                took = max(took, self.monotonic() - self._own_t0)
        took = min(took, self.round_cap(cfg))
        return max(interval, took + interval / 2.0)

    def _fresh_span(self, cfg, known=0, took=0):
        """How long a good sample counts as current.

        At least three periods (see _period) and 15 minutes. With more nodes than one round
        may take, a node is sampled once every ceil(nodes / max_nodes) rounds, so the span also
        covers one whole rotation plus a round, up to the six hours that per-node rows are
        kept. ``known`` and ``took`` are a node count and a round length to use when they are
        larger than what the sampler knows.
        """
        g = cfg["gpu"]
        with self._lock:
            last = self._round or {}
            known = max(known, last.get("nodes_total") or 0,
                        sum(len(w["running"]) for w in self._workers.values()))
        period = self._period(cfg, took)
        rounds = int(math.ceil(known / float(max(1, g["max_nodes"])))) if known else 1
        return max(3 * period, MIN_FRESH, min((rounds + 1) * period, DETAIL_RETENTION))

    def _load_from_store(self, cfg, now, force=False):
        """Pick up recent samples saved by an earlier run (or by another copy of the panel).

        Samples are kept only for my running jobs, so a read before the first collection round
        (the page or `top` asking for the status at start-up) does not count as done: the read
        is repeated when the jobs arrive (update_jobs)."""
        with self._lock:
            if self._loaded and not force:
                return
            self._loaded = self._jobs_ready
        try:
            last = self.store.kv_get("ws:gpu_round")
            known = (last.get("nodes_total") or 0) if isinstance(last, dict) else 0
            took = _round_length(last) if isinstance(last, dict) else 0
            rows = self.store.latest_gpu_nodes(now - self._fresh_span(cfg, known, took))
        except Exception:
            log.exception("cannot read saved GPU samples")
            return
        with self._lock:
            for rec in rows:
                key = rec.get("key")
                if not key or key.split("|", 1)[0] not in self._jobs:
                    continue
                mine = self._nodes.get(key)
                if mine is None or (mine.get("t") or 0) < (rec.get("t") or 0):
                    self._nodes[key] = rec
                    self._attempted[key] = max(self._attempted.get(key, 0), rec.get("t") or 0)
            if isinstance(last, dict) and (self._round is None or
                                           (last.get("started_at") or 0) > (self._round.get("started_at") or 0)):
                self._round = last
                if self._last_start is None or (last.get("started_at") or 0) > self._last_start:
                    self._last_start = last.get("started_at")

    # ------------------------------------------------------------- manual

    def request_round(self):
        """Ask for a round now (the page's button). At most once per MANUAL_MIN_INTERVAL seconds.

        Returns ``{"ok": bool, ...}``: ``started``/``running`` on success, or ``reason`` (and
        ``retry_after`` for ``rate_limited``) when refused.
        """
        cfg = self.cfg_store.get()
        why = self.unavailable(cfg)
        if why is not None:
            return {"ok": False, "reason": why}
        now = self.clock()
        with self._lock:
            running = self._running
        if running or self._round_elsewhere(cfg, now):
            return {"ok": True, "started": False, "running": True}
        with self._lock:
            if self._running:
                return {"ok": True, "started": False, "running": True}
            if self._manual_at is not None and now - self._manual_at < MANUAL_MIN_INTERVAL:
                return {"ok": False, "reason": "rate_limited",
                        "retry_after": int(MANUAL_MIN_INTERVAL - (now - self._manual_at)) + 1}
            self._manual_at = now
            self._manual_pending = True
        self._wake.set()
        return {"ok": True, "started": True, "running": False}

    # -------------------------------------------------------------- round

    def run_round(self, manual=False):
        """Sample one round synchronously; returns the round summary, or None if skipped."""
        cfg = self.cfg_store.get()
        if self.unavailable(cfg) is not None:
            return None
        g = cfg["gpu"]
        ws = cfg["workspace"]
        started = self.clock()
        with self._lock:
            if self._running:
                return None
            self._running = True
            jobs = dict(self._jobs)
            gen = self._gen
            self._own_start = started
            self._last_start = started
            t0 = self._own_t0 = self.monotonic()
        info = {"started_at": started, "finished_at": None, "duration_s": None, "manual": bool(manual),
                "nodes_total": 0, "planned": 0, "sampled": 0, "failed": 0, "skipped": 0, "not_ready": 0,
                "worker_lists": 0, "aborted": None, "errors": {}}
        abort = _RoundAbort()
        saved = current = False
        try:
            self.store.kv_set("ws:gpu_round_at", self._mark(started))
        except Exception:
            log.exception("cannot record the GPU round")
        try:
            plan = self._plan(ws, jobs, g, info, started, abort, gen)
            info["planned"] = len(plan)
            records, dropped = self._sample_all(ws, jobs, plan, g["concurrency"], g["timeout_seconds"], abort,
                                                started, gen)
            info["skipped"] += dropped
            info["aborted"] = abort.kind
            now = self.clock()
            info["finished_at"] = now
            info["duration_s"] = round(self.monotonic() - t0, 1)
            # The length to plan with (see _period): a round that ended early on an
            # authentication or rate-limit error, or in which every node failed (the network
            # was down, so each exec failed at once), says nothing about how long rounds take.
            info["length_s"] = info["duration_s"]
            with self._lock:
                prev = self._round
            failed_all = bool(records) and not any(r["ok"] for r in records)
            if (abort.kind or failed_all) and isinstance(prev, dict):
                info["length_s"] = max(info["duration_s"], _round_length(prev))
            # The checks and the saving happen under the lock, so a reset (the workspace or the
            # account changed) either comes after the round is saved and clears it, or comes
            # first and the round is dropped: the new account never gets the old one's figures.
            with self._lock:
                current = self._gen == gen
                if current:
                    for rec in records:
                        self._apply(rec)
                        if rec["ok"]:
                            info["sampled"] += 1
                        else:
                            info["failed"] += 1
                            info["errors"][rec["error_kind"]] = info["errors"].get(rec["error_kind"], 0) + 1
                    self._round = info
                    if not self._stop.is_set():
                        saved = self._persist(now, records, summarize(self._fresh_nodes(cfg, now)), info)
            if not current:
                log.info("the workspace or account changed during a GPU round; its results are dropped")
            elif saved:
                self._announce_idle(cfg, now)
        finally:
            with self._lock:
                self._running = False
            if not saved:
                self._forget_unfinished(started)
        if self.on_round is not None and not self._stop.is_set():
            try:
                self.on_round()
            except Exception:
                log.exception("GPU round callback failed")
        return info if current else None

    def _mark(self, started):
        return {"t": started, "pid": os.getpid(), "host": _HOST, "alive": self.clock()}

    def _beat(self, started, gen):
        """Refresh this round's mark (see _other_round), unless it was taken back or reset."""
        with self._lock:
            if self._gen != gen:
                return
        try:
            if _mark_start(self.store.kv_get("ws:gpu_round_at")) == started:
                self.store.kv_set("ws:gpu_round_at", self._mark(started))
        except Exception:
            log.debug("cannot refresh the GPU round mark", exc_info=True)

    @staticmethod
    def _listing_due(cached, now, interval):
        """Whether a run's workers must be listed (again) now.

        A list where every worker is Running is kept for the whole run. A list that still had
        workers that were not Running, had none Running, or failed is listed again in the
        next scheduled round (``at`` is the start of the round that listed it), and not in a
        "sample now" round before that.
        """
        if cached is None:
            return True
        if cached["complete"]:
            return False
        return now - cached["at"] >= interval

    def _list_workers(self, ws, key, job, info, started, abort, gen):
        """List the workers of one run with get-workers and cache the result.

        Returns the new cache entry; on failure its ``failed`` is the error kind (and any
        workers known from before are kept). Nothing is cached after a reset (``gen``)."""
        with self._lock:
            info["worker_lists"] += 1
            if self._gen == gen:
                self._attempted[key] = self.clock()
        try:
            listed = self.sco.get_workers(ws, job["name"])
        except ScoError as e:
            log.info("get-workers failed for a GPU round (%s)", e.kind)
            if e.kind in ABORT_KINDS:
                abort.set(e.kind)
            self._beat(started, gen)
            with self._lock:
                old = self._workers.get(key)
                entry = dict(old) if old else {"all": [], "running": []}
                entry.update(at=started, complete=False, failed=e.kind)
                if self._gen == gen:
                    self._workers[key] = entry
            return entry
        self._beat(started, gen)
        gpu_workers = [w for w in listed if WORKER_NAME_RE.fullmatch(w.get("name") or "")
                       and not _NO_ACCELERATOR_RE.search(w.get("resource") or "")]
        names = [w["name"] for w in gpu_workers]
        running = [w["name"] for w in gpu_workers if (w.get("phase") or "").lower() == "running"]
        entry = {"at": started, "all": names, "running": running, "failed": None,
                 "complete": bool(running) and len(running) == len(names)}
        with self._lock:
            if self._gen != gen:
                return entry
            self._workers[key] = entry
            if listed:
                # Workers that are gone (replaced, renamed or scaled down) are forgotten, so
                # their last result does not stay on the page until the run ends.
                keep = set(names)
                prefix = key + "|"
                for nk in [k for k in self._nodes if k.startswith(prefix) and k[len(prefix):] not in keep]:
                    del self._nodes[nk]
                for nk in [k for k in self._attempted if k.startswith(prefix) and k[len(prefix):] not in keep]:
                    del self._attempted[nk]
        return entry

    @staticmethod
    def _expected_nodes(job):
        """How many nodes a run should have, from its spec (at least 1)."""
        return sum(n for _, n in model.node_gpu_pairs(job)) or 1

    def _room_guess(self, key, job):
        """Places a run that is about to be listed is expected to fill: as many as it had
        Running workers last time (at least 1), or its spec's node count if never listed."""
        with self._lock:
            cached = self._workers.get(key)
        if cached is None:
            return self._expected_nodes(job)
        return max(1, len(cached["running"]))

    def _plan(self, ws, jobs, g, info, started, abort, gen):
        """The nodes of this round, in turn order (oldest attempt first).

        Runs whose workers must be listed are chosen in turn order while the plan has room
        and the round has get-workers calls left, and listed together (see _list_many). Until
        it is listed, a run counts as filling as many places as it had Running workers last
        time, or as its spec has nodes if it was never listed. Once a batch is listed, the
        room left is worked out again from what came back, and more runs are listed while
        there is room. The plan is then filled in turn order from the cached and the fresh
        lists; within a run, the workers tried longest ago come first."""
        max_nodes, interval = g["max_nodes"], g["interval_seconds"]
        candidates = []
        with self._lock:
            now = self.clock()
            for key, job in jobs.items():
                if not has_accelerators(job):
                    continue  # a CPU-only job: nothing for nvidia-smi to read
                cached = self._workers.get(key)
                if self._listing_due(cached, now, interval) or not cached["running"]:
                    # A run listed again every round (some workers not Running) takes its turn
                    # by its Running workers tried longest ago, not by when it was last listed:
                    # otherwise one listing would send all of it to the back of the queue,
                    # including the workers the round had no room for.
                    turn = self._attempted.get(key, -1.0)
                    if cached and cached["running"]:
                        turn = min(self._attempted.get(node_key(key, w), -1.0) for w in cached["running"])
                    candidates.append((turn, key, None))
                else:
                    for w in cached["running"]:
                        candidates.append((self._attempted.get(node_key(key, w), -1.0), key, w))
            due = {key for _, key, w in candidates
                   if w is None and self._listing_due(self._workers.get(key), now, interval)}
        candidates.sort(key=lambda c: (c[0], c[1], c[2] or ""))
        listed, tried, probe = {}, set(), True
        while not abort.is_set() and not self._stop.is_set() and self._gen == gen:
            batch, room = [], max_nodes
            for _, key, worker in candidates:
                if worker is not None:
                    room -= 1
                elif key in listed:
                    room -= len(listed[key]["running"])
                elif key in due and key not in tried and room > 0 \
                        and info["worker_lists"] + len(batch) < max_nodes:
                    batch.append(key)
                    room -= self._room_guess(key, jobs[key])
            if not batch:
                break
            tried.update(batch)
            listed.update(self._list_many(ws, jobs, batch, info, started, abort, gen, probe=probe))
            probe = False
        plan, total = [], 0
        for _, key, worker in candidates:
            job = jobs[key]
            if worker is not None:
                total += 1
                if len(plan) < max_nodes:
                    plan.append((key, worker))
                else:
                    info["skipped"] += 1
                continue
            expected = self._expected_nodes(job)
            if key in listed:
                entry, fresh = listed[key], True
            elif key in due:
                # No room left, the round stopped early, or the round has made its share of
                # get-workers calls: this run comes first next round.
                total += expected
                info["skipped"] += expected
                continue
            else:
                with self._lock:
                    entry = self._workers.get(key)
                fresh = False
                if entry is None:  # forgotten meanwhile (a reset): nothing to plan
                    continue
            if entry["failed"] and not entry["running"]:
                total += expected
                info["failed"] += 1
                info["errors"]["workers"] = info["errors"].get("workers", 0) + 1
                continue
            not_ready = len(entry["all"]) - len(entry["running"])
            if fresh or not entry["running"]:
                info["not_ready"] += not_ready
                total += not_ready
            total += len(entry["running"])
            room = max(0, max_nodes - len(plan))
            with self._lock:
                running = sorted(entry["running"], key=lambda w: self._attempted.get(node_key(key, w), -1.0))
            take = running[:room]
            plan.extend((key, w) for w in take)
            info["skipped"] += len(running) - len(take)
        info["nodes_total"] = total
        return plan

    def _list_many(self, ws, jobs, keys, info, started, abort, gen, probe=True):
        """List the workers of the runs ``keys``; returns ``{key: entry}`` for those listed.

        With ``probe`` (the round's first batch) the first call runs alone, so an
        authentication or rate-limit error stops the round after one call; the rest run
        LIST_CONCURRENCY at a time. Runs not listed (the round stopped early, the panel is
        quitting, or a reset) are missing from the result."""
        out = {}
        out_lock = threading.Lock()

        def one(key):
            if self._stop.is_set() or abort.is_set():
                return
            with self._lock:
                if self._gen != gen:
                    return
            entry = self._list_workers(ws, key, jobs[key], info, started, abort, gen)
            with out_lock:
                out[key] = entry

        if not keys:
            return out
        rest = list(keys)
        if probe:
            one(rest.pop(0))
        if rest and not abort.is_set():
            with cf.ThreadPoolExecutor(max_workers=min(LIST_CONCURRENCY, len(rest)),
                                       thread_name_prefix="gpu-list") as pool:
                for fut in [pool.submit(one, k) for k in rest]:
                    fut.result()
        return out

    def _sample_all(self, ws, jobs, plan, concurrency, timeout, abort, started, gen):
        """Run the queries of ``plan``; returns (records, number of nodes not tried)."""
        if not plan:
            return [], 0
        records, dropped = [], 0
        with cf.ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix="gpu") as pool:
            futures = [pool.submit(self._sample_node, ws, key, jobs[key], worker, timeout, abort, started, gen)
                       for key, worker in plan]
            for fut in futures:
                try:
                    rec = fut.result()
                except Exception:  # pragma: no cover - _sample_node catches everything
                    log.exception("GPU sample crashed")
                    continue
                if rec is None:
                    dropped += 1
                else:
                    records.append(rec)
        return records, dropped

    def _sample_node(self, ws, key, job, worker, timeout, abort, started, gen):
        if self._stop.is_set() or abort.is_set():
            return None
        t = self.clock()
        with self._lock:
            if self._gen != gen:
                return None  # the workspace or account changed: the rest of the round is not run
            self._attempted[node_key(key, worker)] = t
        self._beat(started, gen)
        t0 = time.monotonic()
        rec = {"key": node_key(key, worker), "job_key": key, "job": job["name"], "worker": worker,
               "t": t, "ok": False, "error": None, "error_kind": None, "ms": None}
        try:
            parsed = parse_smi(self.sco.gpu_query(ws, job["name"], worker, timeout=timeout))
        except ScoError as e:
            rec["error_kind"] = e.kind if e.kind in ERROR_LABELS else "server"
            rec["error"] = e.message
            log.info("GPU sample failed (%s)", rec["error_kind"])
            if rec["error_kind"] in ABORT_KINDS:
                abort.set(rec["error_kind"])
        except Exception as e:
            log.exception("GPU sample failed")
            rec["error_kind"] = "parse"
            rec["error"] = "内部错误：%s" % type(e).__name__
        else:
            rec.update(ok=True, gpus=parsed["gpus"], procs=parsed["procs"], samples=parsed["samples"],
                       sampled_at=t)
        rec["ms"] = int((time.monotonic() - t0) * 1000)
        self._beat(started, gen)
        return rec

    def _apply(self, rec):
        """Merge one result into the node table (caller holds the lock)."""
        key = rec["key"]
        prev = self._nodes.get(key)
        if rec["ok"]:
            before = {g["index"]: g for g in (prev or {}).get("gpus") or []}
            for g in rec["gpus"]:
                old = before.get(g["index"]) or {}
                g["low"] = is_low(g)
                if idle_candidate(g):
                    g["idle_streak"] = (old.get("idle_streak") or 0) + 1
                    g["idle_since"] = old.get("idle_since") if old.get("idle_streak") else rec["t"]
                else:
                    g["idle_streak"], g["idle_since"] = 0, None
                g["maybe_idle"] = g["idle_streak"] >= IDLE_STREAK
            self._nodes[key] = rec
            return
        if rec["error_kind"] == "not_found":
            self._workers.pop(rec["job_key"], None)  # the workers changed: list them again
        merged = dict(prev) if prev and prev.get("gpus") else dict(rec)
        merged.update(t=rec["t"], ok=False, error=rec["error"], error_kind=rec["error_kind"], ms=rec["ms"])
        self._nodes[key] = merged

    def _persist(self, now, records, summary, info):
        """Save the round; True on success. All readings of a round carry the time it ended."""
        try:
            self.store.add_gpu_round(now, [self._nodes[r["key"]] for r in records if r["key"] in self._nodes],
                                     trend_point(now, summary), card_samples(records), info)
            return True
        except Exception:
            log.exception("cannot save GPU samples")
            return False

    def _forget_unfinished(self, started):
        """A round that ends without being saved (the panel is quitting, it failed, or it was
        dropped after a reset) takes back its start mark, so other copies of the panel, and
        this one after a restart, do not wait for it to finish. Also used for the mark of
        another copy's round that is gone (see _other_round)."""
        try:
            if _mark_start(self.store.kv_get("ws:gpu_round_at")) == started:
                self.store.kv_set("ws:gpu_round_at", None)
        except Exception:
            log.debug("cannot clear the GPU round mark", exc_info=True)

    def _at_rest(self, cfg, now):
        """``[(node key, job, [(worker, index of the card, Standing)])]``: the cards of my running jobs that do not
        compute, whether they hold memory or not. The verdict is that of the pages, on the same samples."""
        from . import analytics  # that module needs this one
        with self._lock:
            jobs = dict(self._jobs)
            if not any(g.get("low") for n in self._fresh_nodes(cfg, now) for g in n["gpus"]):
                return []
        try:
            cards = analytics.by_card(self.store.gpu_samples_since(analytics.matrix_since(now, 0)))
            fresh = analytics.fresh_for(cards, cfg["gpu"]["interval_seconds"])
            older, out = analytics.LookBack(self.store.gpu_samples_since, now), {}
            for node, gpu, key, some in cards:
                job = jobs.get(key)
                if job is None or job.get("started") is None:
                    continue
                verdict = analytics.standing(some, job["started"], now, fresh, older)
                if verdict.state in ("idle", "stall"):
                    out.setdefault(node, (node, job, []))[2].append((node.split("|", 1)[1], gpu, verdict))
        except Exception:
            log.exception("cannot tell which cards are at rest")
            return []
        return list(out.values())

    def _announce_idle(self, cfg, now):
        """One message per stretch and node. The stretch is named by when it began. That moves with the oldest
        sample once a stretch goes back that far, so a long one is only told for a node of which nothing was
        said before."""
        if self.emit is None or not cfg["notify"].get("gpu_idle"):
            return
        for node, job, cards in self._at_rest(cfg, now):
            first = min((v for _, _, v in cards), key=lambda v: (v.low_since, not v.longer))
            name, long = "gpu_idle:%s:" % node, first.longer or now - first.low_since > LONG_REST_S
            if long and self.store.was_told(name):
                continue
            self.emit(cfg, now, "gpu_idle", "warn", IDLE_TITLE, rest_text(job, cards, now), job=job["name"],
                      dedupe=name + ("long" if long else str(int(first.low_since))))

    # ---------------------------------------------------------------- views

    def fresh_nodes(self, cfg, now):
        """The nodes of my running jobs whose last good sample still says what they do now."""
        if self.unavailable(cfg) is not None:
            return []
        with self._lock:
            return self._fresh_nodes(cfg, now)

    def _fresh_nodes(self, cfg, now, span=None):
        span = self._fresh_span(cfg) if span is None else span
        return [n for k, n in self._nodes.items()
                if k.split("|", 1)[0] in self._jobs and n.get("gpus")
                and (n.get("sampled_at") or 0) >= now - span]

    def models_by_job(self):
        """``{job key: GPU model name}`` from the latest samples."""
        out = {}
        with self._lock:
            counts = {}
            for n in self._nodes.values():
                for g in n.get("gpus") or []:
                    if g.get("name"):
                        c = counts.setdefault(n["job_key"], {})
                        c[g["name"]] = c.get(g["name"], 0) + 1
        for key, c in counts.items():
            out[key] = max(c.items(), key=lambda kv: (kv[1], kv[0]))[0]
        return out

    def status(self, cfg, now):
        g = cfg["gpu"]
        why = self.unavailable(cfg)
        with self._lock:
            running = self._running
        # Another copy of the panel on this data directory is sampling these nodes right now;
        # this one waits for its results (and "sample now" answers that a round is running).
        # A round it has just finished is picked up here already, not only at the next tick.
        elsewhere, floor = False, None
        if why is None and not running:
            state, floor = self._sync_other(cfg, now)
            elsewhere = state == "running"
        with self._lock:
            span = self._fresh_span(cfg)
            period = self._period(cfg)
            fresh = self._fresh_nodes(cfg, now, span)
            summary = summarize(fresh)
            errors = {}
            for k, n in self._nodes.items():
                if k.split("|", 1)[0] in self._jobs and n.get("ok") is False:
                    errors[n["error_kind"]] = errors.get(n["error_kind"], 0) + 1
            missed = self._missed() if why is None else []
            nodes_known = sum(len(w["running"]) for w in self._workers.values())
            info = dict(self._round) if self._round else None
            if info is not None:
                info["errors"] = dict(info.get("errors") or {})
            manual_ready = (self._manual_at + MANUAL_MIN_INTERVAL) if self._manual_at is not None else None
        next_at = None
        if why is None and not elsewhere:
            due = self._due_at(cfg)
            if floor is not None:
                due = floor if due is None else max(due, floor)
            next_at = now if due is None else due
        return {
            "enabled": bool(g["enabled"]),
            "supported": self.supported,
            "reason": why,
            "reason_text": REASON_TEXT.get(why),
            "interval_seconds": g["interval_seconds"],
            "concurrency": g["concurrency"],
            "timeout_seconds": g["timeout_seconds"],
            "max_nodes": g["max_nodes"],
            "running": running,
            "elsewhere": elsewhere,
            "next_round_at": next_at,
            "manual_min_interval": MANUAL_MIN_INTERVAL,
            "manual_ready_at": manual_ready,
            "nodes_known": nodes_known,
            "fresh_seconds": round(span, 1),
            "period_seconds": round(period, 1),
            "round": info,
            "summary": summary,
            "errors": errors,
            "missed": missed,
            "thresholds": {"low_util_pct": LOW_UTIL_PCT, "idle_mem_pct": IDLE_MEM_PCT, "idle_streak": IDLE_STREAK,
                           "settle_seconds": SETTLE_S},
        }

    def _missed(self):
        """The nodes of my running jobs that could not be read the last time, the newest first (caller holds the
        lock). A job whose workers could not even be listed has one entry without a worker."""
        out = [{"run": n["job_key"], "worker": n["worker"], "t": n["t"], "kind": n["error_kind"]}
               for n in self._nodes.values() if n["job_key"] in self._jobs and n.get("ok") is False]
        out += [{"run": key, "worker": "", "t": w["at"], "kind": "workers"}
                for key, w in self._workers.items() if key in self._jobs and w["failed"] and not w["running"]]
        return sorted(out, key=lambda m: (-(m["t"] or 0), m["run"], m["worker"]))[:MAX_MISSED]

    def nodes_view(self, cfg, now):
        """One row per known node of my running jobs, sampled or not, for the detail page."""
        span = self._fresh_span(cfg)
        rows = []
        with self._lock:
            seen = set()
            for key, job in self._jobs.items():
                workers = (self._workers.get(key) or {}).get("running") or []
                names = list(workers) + [n["worker"] for nk, n in self._nodes.items()
                                         if n["job_key"] == key and n["worker"] not in workers]
                for w in names:
                    nk = node_key(key, w)
                    if nk in seen:
                        continue
                    seen.add(nk)
                    rows.append(self._row(job, key, w, self._nodes.get(nk), now, span))
        rows.sort(key=lambda r: (r["job"], r["worker"]))
        return rows

    @staticmethod
    def _row(job, key, worker, node, now, span):
        row = {
            "key": node_key(key, worker), "job": job["name"], "uid": job.get("uid") or "",
            "display_name": job.get("display_name") or "", "cluster": job.get("cluster") or "",
            "cluster_display": job.get("cluster_display") or "", "quota": job.get("quota") or "",
            "spec_desc": job.get("spec_desc") or "", "node_gpus": _node_gpus_per_worker(job),
            "worker": worker, "state": "pending", "t": None, "sampled_at": None, "stale": False,
            "error": None, "error_kind": None, "ms": None, "samples": None, "gpus": [], "procs": [],
        }
        if node:
            row.update(t=node.get("t"), sampled_at=node.get("sampled_at"), error=node.get("error"),
                       error_kind=node.get("error_kind"), ms=node.get("ms"), samples=node.get("samples"),
                       gpus=node.get("gpus") or [], procs=node.get("procs") or [])
            row["state"] = "ok" if node.get("ok") else "error"
            row["stale"] = bool(row["sampled_at"]) and row["sampled_at"] < now - span
        return row

    def idle_alerts(self, cfg):
        """One alert per job with cards that do not compute (current state, rebuilt every time)."""
        if self.unavailable(cfg) is not None:
            return []
        now, by_job = self.clock(), {}
        for node, job, cards in self._at_rest(cfg, now):
            by_job.setdefault(node.split("|", 1)[0], (job, []))[1].extend(cards)
        return [{"kind": "gpu_idle", "level": "warn", "title": IDLE_TITLE, "body": rest_text(job, cards, now),
                 "job": job["name"]} for _, (job, cards) in sorted(by_job.items())]


REASON_TEXT = {
    "unsupported": UNSUPPORTED_TTY,
    "disabled": "在设置里关掉了“读显卡”",
    "no_workspace": "还没有设置工作空间",
    "no_user": "还没有设置账号，分不出哪些任务是我的",
}
