"""Job normalization.

``normalize_job`` copies a fixed whitelist of fields out of a raw job record.
Everything else in the raw record (startup scripts, environment variables,
mounts, ...) is dropped here and never stored or served.
"""

import calendar
import re

ACTIVE_PHASES = ("queued", "starting", "running", "recovering", "stopping")
# Fields of a normalized job, in the order normalize_job builds them (exports use this order).
JOB_FIELDS = ("name", "uid", "display_name", "user", "mine", "cluster", "cluster_display", "quota",
              "priority", "spec", "spec_desc", "gpus", "mig", "cpu", "mem_gib", "nodes", "ready",
              "node_gpus", "state", "phase", "created", "started", "completed", "suspended", "updated", "image",
              "wait_s", "run_s", "maybe_preempted")
PENDING_STATES = ("STARTING", "INIT", "CREATING", "WAITING", "QUEUEING")

_PHASE_BY_STATE = {
    "RUNNING": "running",
    "RESTARTING": "recovering",
    "RECOVERING": "recovering",
    "SUSPENDING": "stopping",
    "DELETING": "stopping",
    "SUCCEEDED": "succeeded",
    "FAILED": "failed",
    "SUSPENDED": "stopped",
    "DELETED": "deleted",
}

_TIME_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(\.\d+)?\s*(Z|[+-]\d{2}:?\d{2})?$")


def parse_time(value):
    """RFC 3339 string -> epoch seconds (float), or None for missing/zero times."""
    if not value or not isinstance(value, str):
        return None
    m = _TIME_RE.match(value.strip())
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    if y < 1971:
        return None
    try:
        t = float(calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)))
    except (ValueError, OverflowError):
        return None
    if m.group(7):
        t += float(m.group(7))
    tz = m.group(8)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        t -= sign * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
    return t


def _num(value):
    """'22' / 22 / '7.5' / '230Gi' -> float; anything else -> 0.0."""
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.match(r"^\s*(\d+(?:\.\d+)?)", value)
        if m:
            return float(m.group(1))
    return 0.0


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def phase_of(state, started, ready):
    state = (state or "").upper()
    if state in _PHASE_BY_STATE:
        return _PHASE_BY_STATE[state]
    if state in PENDING_STATES:
        return "queued" if started is None and ready == 0 else "starting"
    return "unknown"


def normalize_job(raw, me="", now=0.0):
    """Return the whitelisted, derived view of a raw job record."""
    raw = _dict(raw)
    ownership = _dict(raw.get("ownership"))
    pool = _dict(raw.get("resource_pool"))
    sched = _dict(raw.get("scheduling"))
    roles = [r for r in _list(raw.get("roles")) if isinstance(r, dict)]

    gpus = mig = 0
    cpu = mem = 0.0
    nodes = ready = 0
    spec = spec_desc = image = ""
    per_node = {}  # GPUs per worker -> number of workers
    for ri, role in enumerate(roles):
        replicas = int(_num(role.get("total_replicas")))
        nodes += replicas
        specs = [s for s in _list(role.get("resource_spec")) if isinstance(s, dict)]
        if ri == 0:
            image = str(role.get("image_path") or "").rstrip("/").rsplit("/", 1)[-1]
        role_gpus = 0
        for si, rs in enumerate(specs):
            if ri == 0 and si == 0:
                spec = str(rs.get("name") or "")
                spec_desc = str(rs.get("description") or "")
            ready += int(_num(rs.get("replicas")))
            req = _dict(rs.get("requests")) or _dict(rs.get("limits"))
            role_gpus += int(_num(req.get("nvidia.com/gpu")))
            gpus += int(_num(req.get("nvidia.com/gpu"))) * replicas
            for key, val in req.items():
                if isinstance(key, str) and key.startswith("nvidia.com/mig-"):
                    mig += int(_num(val)) * replicas
            cpu += _num(req.get("cpu")) * replicas
            mem += _num(req.get("memory")) * replicas
        if replicas > 0:
            per_node[role_gpus] = per_node.get(role_gpus, 0) + replicas

    user = str(ownership.get("user_name") or "")
    state = str(raw.get("state") or "").upper()
    created = parse_time(raw.get("create_time"))
    started = parse_time(raw.get("start_time"))
    quota = str(sched.get("quota_type") or "").upper() or "UNKNOWN"
    job = {
        "name": str(raw.get("name") or ""),
        "uid": str(raw.get("uid") or ""),
        "display_name": str(raw.get("display_name") or ""),
        "user": user,
        "mine": bool(me) and user == me,
        "cluster": str(pool.get("name") or ""),
        "cluster_display": str(pool.get("display_name") or ""),
        "quota": quota,
        "priority": str(sched.get("priority") or ""),
        "spec": spec,
        "spec_desc": spec_desc,
        "gpus": gpus,
        "mig": mig,
        "cpu": round(cpu, 2),
        "mem_gib": round(mem, 2),
        "nodes": nodes,
        "ready": ready,
        "node_gpus": [[g, n] for g, n in sorted(per_node.items(), reverse=True)],
        "state": state,
        "phase": phase_of(state, started, ready),
        "created": created,
        "started": started,
        "completed": parse_time(raw.get("complete_time")),
        "suspended": parse_time(raw.get("suspend_time")),
        "updated": parse_time(raw.get("update_time")),
        "image": image,
        "wait_s": None,
        "run_s": None,
        "maybe_preempted": False,
    }
    return refresh(job, now, me)


def refresh(job, now, me=None):
    """Recompute time-dependent and user-dependent fields in place."""
    if me is not None:
        job["mine"] = bool(me) and job.get("user") == me
    created, started = job.get("created"), job.get("started")
    if started is not None and created is not None:
        job["wait_s"] = max(0.0, started - created)
    elif job.get("phase") == "queued" and created is not None:
        job["wait_s"] = max(0.0, now - created)
    else:
        job["wait_s"] = None
    if started is not None:
        end = job.get("completed") or job.get("suspended") or now
        job["run_s"] = max(0.0, end - started)
    else:
        job["run_s"] = None
    job["maybe_preempted"] = (job.get("quota") == "SPOT" and job.get("state") == "FAILED"
                              and started is not None)
    return job


def node_gpu_pairs(job):
    """``[(GPUs per worker, number of workers), ...]`` of a job.

    Records stored by older versions have no ``node_gpus``; their total is spread evenly over
    the workers when it divides, and otherwise counted as one worker.
    """
    pairs = job.get("node_gpus")
    if isinstance(pairs, list) and pairs:
        out = []
        for p in pairs:
            if isinstance(p, (list, tuple)) and len(p) == 2:
                g, n = int(p[0] or 0), int(p[1] or 0)
                if n > 0:
                    out.append((g, n))
        if out:
            return out
    nodes, gpus = int(job.get("nodes") or 0), int(job.get("gpus") or 0)
    if nodes > 0 and gpus % nodes == 0:
        return [(gpus // nodes, nodes)]
    if gpus or nodes:
        return [(gpus, 1)]
    return []


def is_active(job):
    return job.get("phase") in ACTIVE_PHASES


def end_time(job):
    """When an inactive job ended (best effort)."""
    return job.get("completed") or job.get("suspended") or job.get("updated")


def mark_deleted(job, now, last_seen=None):
    """A job that disappeared (describe returned 404).

    It ended some time after it was last listed; ``last_seen`` is used as the end time
    so a deletion noticed only after a long gap (sleep, panel closed) does not count
    the whole gap as run time.
    """
    job["state"] = "DELETED"
    job["phase"] = "deleted"
    if not job.get("completed") and not job.get("suspended"):
        end = now if last_seen is None else min(now, last_seen)
        if job.get("started") is not None:
            end = max(end, job["started"])
        job["completed"] = end
    job["updated"] = now
    return job


def job_key(job):
    """Identifies one run of a job: names can be reused after a job is deleted."""
    uid = job.get("uid")
    if uid:
        return "%s:%s" % (job.get("name") or "", uid)
    return "%s:%d" % (job.get("name") or "", int(job.get("created") or 0))


def same_run(a, b):
    """Whether two records describe the same run of a job."""
    if a.get("name") != b.get("name"):
        return False
    if a.get("uid") and b.get("uid"):
        return a["uid"] == b["uid"]
    return int(a.get("created") or 0) == int(b.get("created") or 0)


def find_afs_volume(raw_jobs, me, afs_dir):
    """Find my AFS volume id from ``mount[]`` of my raw job records (read once, then dropped)."""
    if not me or not afs_dir:
        return None
    for raw in raw_jobs or ():
        raw = _dict(raw)
        if _dict(raw.get("ownership")).get("user_name") != me:
            continue
        for m in _list(raw.get("mount")):
            m = _dict(m)
            if m.get("type") == "PV_AFS" and m.get("subdir") == afs_dir and m.get("id"):
                vid = str(m["id"])
                if re.match(r"^[0-9A-Fa-f-]{8,64}$", vid):
                    return vid
    return None
