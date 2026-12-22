"""Pure functions that turn normalized jobs into the numbers shown on the panel.

Every function takes ``now`` explicitly and has no side effects.
"""

import math
import re
from collections import deque

from .model import ACTIVE_PHASES, end_time, holds_gpus, job_key, node_gpu_pairs

HIST_EDGES = (0, 5, 15, 30, 60, 120, 240, 480)
QUOTAS = ("SPOT", "RESERVED")
DAY = 86400.0
HOUR = 3600.0

# What changes the AFS usage by more than this many steps of the platform, and by more than this share of the
# quota, within so long is somebody who copies, not the way in which it grows. Nothing but deleting makes it fall,
# and that takes longer: a million small files are gone after a day.
JUMP_STEPS, JUMP_SHARE, JUMP_S, FALL_S = 3, .1, 3 * HOUR, DAY
PACE_STEPS, PACE_S = 2, 3 * DAY  # after so many steps or so long the readings tell how fast it grows, see _pace


def r1(x):
    return None if x is None else round(float(x), 1)


def r2(x):
    return None if x is None else round(float(x), 2)


def percentile(values, q):
    """Linear-interpolated percentile (q in 0..100); None for an empty input."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return float(vals[0])
    pos = (len(vals) - 1) * q / 100.0
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def histogram(values):
    edges = list(HIST_EDGES) + [None]
    out = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        n = sum(1 for v in values if v >= lo and (hi is None or v < hi))
        out.append({"lo": lo, "hi": hi, "n": n})
    return out


def small_stats(values):
    return dict({"p%d" % p: r1(percentile(values, p)) for p in (50, 80, 90)}, n=len(values))


def pct_text(pct):
    """A share as every page writes it: "86%"."""
    return "%d%%" % int(pct + .5)


def wait_block(samples):
    """``samples``: list of (wait_minutes, gpus) -> full statistics block."""
    waits = [w for w, _ in samples]
    by_gpus = {}
    for w, g in samples:
        by_gpus.setdefault(str(int(g or 0)), []).append(w)
    return {
        "n": len(waits),
        "p50": r1(percentile(waits, 50)),
        "p90": r1(percentile(waits, 90)),
        "mean": r1(sum(waits) / len(waits)) if waits else None,
        "max": r1(max(waits)) if waits else None,
        "hist": histogram(waits),
        "by_gpus": {k: small_stats(v) for k, v in sorted(by_gpus.items(), key=lambda kv: int(kv[0]))},
    }


def wait_minutes(job):
    s, c = job.get("started"), job.get("created")
    if s is None or c is None:
        return None
    return max(0.0, s - c) / 60.0


def started_since(jobs, since):
    return [j for j in jobs if j.get("started") is not None and j["started"] >= since
            and j.get("created") is not None]


def gpu_hours(job, start, end, now):
    """GPU hours of ``job`` inside [start, end]."""
    s = job.get("started")
    g = job.get("gpus") or 0
    if s is None or not g:
        return 0.0
    if job.get("phase") in ACTIVE_PHASES:
        e = now
    else:
        e = end_time(job) or s
    lo, hi = max(s, start), min(e, end)
    return max(0.0, hi - lo) / HOUR * g


def ended_since(job, since):
    if job.get("phase") in ACTIVE_PHASES:
        return False
    e = end_time(job)
    return e is not None and e >= since


def ends_24h(ended):
    """How many of these runs finished, failed and were taken back. No run is in two of them: a spot run that was
    taken back is told apart from those that failed, though the platform calls both failed."""
    return {"finished_24h": sum(1 for j in ended if j.get("phase") == "succeeded"),
            "failed_24h": sum(1 for j in ended if j.get("phase") == "failed" and not j.get("maybe_preempted")),
            "reclaimed_24h": sum(1 for j in ended if j.get("maybe_preempted"))}


def _blank_counts():
    return {"running_jobs": 0, "running_gpus": 0, "queued_jobs": 0, "queued_gpus": 0,
            "starting_jobs": 0, "starting_gpus": 0, "recovering_jobs": 0}


def is_running(job):
    """Whether the job has its GPUs now. With is_queued this is how everything is counted: an active
    job either has them or waits for them, as in /api/series."""
    return holds_gpus(job.get("phase"), job.get("started"))


def is_queued(job):
    return job.get("phase") in ACTIVE_PHASES and not is_running(job)


def count_block(jobs):
    """Jobs and GPUs that run and that wait. Those that are ``starting`` or ``recovering`` are among
    them, and also counted apart."""
    c = _blank_counts()
    for j in jobs:
        p, g = j.get("phase"), j.get("gpus") or 0
        if is_running(j):
            c["running_jobs"] += 1
            c["running_gpus"] += g
        elif is_queued(j):
            c["queued_jobs"] += 1
            c["queued_gpus"] += g
        if p == "starting":
            c["starting_jobs"] += 1
            c["starting_gpus"] += g
        elif p == "recovering":
            c["recovering_jobs"] += 1
    return c


def _quota_gpus(jobs, quota, which):
    return sum(j.get("gpus") or 0 for j in jobs if j.get("quota") == quota and which(j))


def active_only(jobs):
    return [j for j in jobs if j.get("phase") in ACTIVE_PHASES]


def summarize_ws(jobs):
    act = active_only(jobs)
    s = count_block(act)
    s["active_users"] = len({j.get("user") for j in act if j.get("user")})
    s["spot_running_gpus"] = _quota_gpus(act, "SPOT", is_running)
    s["reserved_running_gpus"] = _quota_gpus(act, "RESERVED", is_running)
    s["spot_queued_gpus"] = _quota_gpus(act, "SPOT", is_queued)
    s["reserved_queued_gpus"] = _quota_gpus(act, "RESERVED", is_queued)
    return s


def reserved_occupied_gpus(jobs, me):
    """My standard GPUs that are held right now (running, starting or recovering). RESERVED jobs on a
    debug cluster are not among them: the standard quota does not count those."""
    return sum(j.get("gpus") or 0 for j in jobs
               if j.get("user") == me and j.get("quota") == "RESERVED" and cluster_kind(j.get("cluster")) == "computing"
               and j.get("phase") in ("running", "starting", "recovering"))


def summarize_mine(jobs, me, now, reserved_quota):
    mine = [j for j in jobs if me and j.get("user") == me]
    act = active_only(mine)
    c = count_block(act)
    since = now - DAY
    ends = ends_24h([j for j in mine if ended_since(j, since)])
    return dict({
        "running_jobs": c["running_jobs"],
        "running_gpus": c["running_gpus"],
        "queued_jobs": c["queued_jobs"],
        "queued_gpus": c["queued_gpus"],
        "starting_jobs": c["starting_jobs"],
        "reserved_running_gpus": _quota_gpus(act, "RESERVED", is_running),
        "reserved_quota_gpus": reserved_quota,
        "spot_running_gpus": _quota_gpus(act, "SPOT", is_running),
        "gpu_hours_24h": r2(sum(gpu_hours(j, since, now, now) for j in mine)),
        "maybe_preempted_24h": ends["reclaimed_24h"],  # what reclaimed_24h was called before 1.0
    }, **ends)


def project_rows(jobs, heads, now, cards, pool=False):
    """My jobs by project, for the snapshot.

    ``jobs`` are the active ones and those that ended lately, each with its ``project`` (None for
    somebody else's) and with ``serving``, the project it works for when that is another one. ``heads``
    are the projects in their order, ``cards`` what gpu.summarize says about the cards of each.
    ``pool``: whether anything is known about lending. A project is there when one of ``jobs`` is of
    it or works for it: whatever the lists of the snapshot name has its name and colour here."""
    since, by, serving = now - DAY, {}, {}
    for j in jobs:
        if j.get("project") is None:
            continue
        by.setdefault(j["project"], []).append(j)
        works_for = j.get("serving") or j["project"]
        serving[works_for] = serving.get(works_for, 0) + (j.get("gpus") or 0 if is_running(j) else 0)
    rows = []
    for head in heads:
        some, seen = by.get(head["id"], ()), cards.get(head["id"]) or {}
        if not some and head["id"] not in serving:
            continue
        counts = count_block(active_only(some))
        rows.append(dict(
            head,
            running_jobs=counts["running_jobs"], running_gpus=counts["running_gpus"],
            queued_jobs=counts["queued_jobs"], queued_gpus=counts["queued_gpus"],
            gpu_hours_24h=r2(sum(gpu_hours(j, since, now, now) for j in some)),
            **ends_24h([j for j in some if ended_since(j, since)]),
            sampled_gpus=seen.get("gpus", 0), util=seen.get("avg_util"), mem_pct=seen.get("avg_mem_pct"),
            low_gpus=seen.get("low_gpus", 0), idle_gpus=seen.get("idle_gpus", 0),
            serving_gpus=serving.get(head["id"], 0) if pool else None))
    return rows


# What the pages call the sources of a round (js/core/status.js).
SOURCE_NAMES = {"jobs_active": "活跃任务", "jobs_recent": "新任务", "cci": "CCI 容器", "afs": "AFS 用量"}


def cluster_kind(name):
    return "debug" if "debug" in (name or "") else "computing"


# What the names of all clusters have in common tells none of them apart.
_COMMON_WORDS = {"computing", "compute", "gpu", "cluster", "pool", "debug", "mig"}


def cluster_label(name):
    """What a cluster is called in a sentence: "集群 B" for "gpu-cluster-b", "调试 MIG" for "debug-mig-cluster-1".

    The pages write the names in the same way (js/core/names.js), and shorten those in the notices themselves. A
    message has no page around it."""
    words = [w for w in re.split(r"[-_\s]+", name or "") if w]
    lower = {w.lower() for w in words}
    tag = "" if "debug" not in lower else "调试 MIG" if "mig" in lower else "调试"
    rest = "-".join(w for w in words if w.lower() not in _COMMON_WORDS)
    if 0 < len(rest) <= 2:
        rest = rest.upper() if tag else "集群 " + rest.upper()
    return " ".join(x for x in (tag, rest) if x) or name or "未知"


def joined(*parts):
    """Pieces of a sentence, with a space only where Chinese meets a Latin letter or a digit: "评测利用率偏低",
    "Agent RL 利用率偏低"."""
    out = ""
    for part in parts:
        out += " " if out and part and _meet(out[-1], part[0]) else ""
        out += part
    return out


def _meet(a, b):
    def latin(c):
        return c.isascii() and c.isalnum()

    def chinese(c):
        return "\u4e00" <= c <= "\u9fff"
    return latin(a) and chinese(b) or chinese(a) and latin(b)


def cluster_rows(jobs, cci_apps, now):
    act = active_only(jobs)
    names = {}
    for j in jobs:
        if j.get("cluster"):
            names.setdefault(j["cluster"], j.get("cluster_display") or "")
            if not names[j["cluster"]] and j.get("cluster_display"):
                names[j["cluster"]] = j["cluster_display"]
    for a in cci_apps or ():
        if a.get("cluster"):
            names.setdefault(a["cluster"], a.get("cluster_display") or "")
    h6, h1 = now - 6 * HOUR, now - HOUR
    rows = []
    for name, display in names.items():
        cj = [j for j in jobs if j.get("cluster") == name]
        ca = [j for j in act if j.get("cluster") == name]
        counts = count_block(ca)
        by_quota = {}
        for q in QUOTAS:
            qc = count_block([j for j in ca if j.get("quota") == q])
            by_quota[q] = {k: qc[k] for k in ("running_jobs", "running_gpus", "queued_jobs", "queued_gpus")}
        queued = [j for j in ca if is_queued(j) and j.get("created") is not None]
        recent = started_since(cj, h6)
        waits = [wait_minutes(j) for j in recent]
        eta = [wait_minutes(j) for j in recent if j.get("gpus") == 1 and j.get("quota") == "SPOT"]
        failed_spot = [j for j in cj if j.get("phase") == "failed" and j.get("quota") == "SPOT"
                       and ended_since(j, h1)]
        row = {
            "name": name,
            "display_name": display,
            "kind": cluster_kind(name),
            "running_jobs": counts["running_jobs"],
            "running_gpus": counts["running_gpus"],
            "queued_jobs": counts["queued_jobs"],
            "queued_gpus": counts["queued_gpus"],
            "starting_jobs": counts["starting_jobs"],
            "starting_gpus": counts["starting_gpus"],
            "by_quota": by_quota,
            "oldest_queue_min": r1(max((now - j["created"]) / 60.0 for j in queued)) if queued else None,
            "wait_recent": dict(hours=6, **small_stats(waits)),
            "eta_1gpu_spot_min": r1(percentile(eta, 50)) if len(eta) >= 3 else None,
            "eta_samples": len(eta),
            "started_1h": sum(1 for j in cj if j.get("started") is not None and j["started"] >= h1),
            "finished_1h": sum(1 for j in cj if ended_since(j, h1)),
            "failed_spot_1h": len(failed_spot),
            "short_spot_fail_1h": sum(
                1 for j in failed_spot if j.get("started") is not None
                and (end_time(j) or j["started"]) - j["started"] <= 15 * 60),
            "cci_running": sum(1 for a in cci_apps or () if a.get("cluster") == name
                               and a.get("state") == "RUNNING"),
        }
        rows.append(row)
    rows.sort(key=lambda r: (r["kind"] != "computing", r["name"]))
    return rows


def user_rows(jobs, me, now, show_other_users=True):
    since = now - DAY
    by = {}
    for j in jobs:
        u = j.get("user") or "?"
        r = by.get(u)
        if r is None:
            r = by[u] = {"user": u, "mine": bool(me) and u == me, "running_jobs": 0,
                         "running_gpus": 0, "queued_jobs": 0, "queued_gpus": 0,
                         "jobs_24h": 0, "gpu_hours_24h": 0.0, "failed_24h": 0, "reclaimed_24h": 0}
        g = j.get("gpus") or 0
        if is_running(j):
            r["running_jobs"] += 1
            r["running_gpus"] += g
        elif is_queued(j):
            r["queued_jobs"] += 1
            r["queued_gpus"] += g
        if j.get("created") is not None and j["created"] >= since:
            r["jobs_24h"] += 1
        r["gpu_hours_24h"] += gpu_hours(j, since, now, now)
        if j.get("phase") == "failed" and ended_since(j, since):
            r["reclaimed_24h" if j.get("maybe_preempted") else "failed_24h"] += 1
    rows = list(by.values())
    for r in rows:
        r["gpu_hours_24h"] = r2(r["gpu_hours_24h"])
    rows.sort(key=lambda r: (-r["running_gpus"], -r["queued_gpus"], -r["gpu_hours_24h"], r["user"]))
    if not show_other_users:
        rows = [r for r in rows if r["mine"]]
    return rows


def cci_summary(apps):
    running = [a for a in apps if a.get("state") == "RUNNING"]
    return {
        "apps": len(apps),
        "running": len(running),
        "running_gpus": sum((a.get("gpus") or 0) * (a.get("ready") or 0) for a in running),
        "mine_running": sum(1 for a in running if a.get("mine")),
    }


_PHASE_ORDER = {"running": 0, "starting": 1, "recovering": 2, "stopping": 3, "queued": 4}


def sort_active(jobs):
    return sorted(jobs, key=lambda j: (not j.get("mine"), _PHASE_ORDER.get(j.get("phase"), 9),
                                       j.get("created") or 0, j.get("name")))


def recent_finished(jobs, now, hours, limit=300):
    since = now - hours * HOUR
    done = [j for j in jobs if ended_since(j, since)]
    done.sort(key=lambda j: end_time(j) or 0, reverse=True)
    return done[:limit]


# Worker sizes always listed in a node composition, even when nobody uses them right now.
NODE_SIZES = (1, 2, 4, 8)


def _mix(entries):
    """``entries``: [(job, gpus per worker, workers)] -> nodes, GPUs and jobs by worker size."""
    by, jobs = {}, set()
    for job, g, n in entries:
        b = by.setdefault(g, {"gpus": g, "nodes": 0, "gpu_total": 0, "jobs": set(), "models": {}})
        b["nodes"] += n
        b["gpu_total"] += g * n
        b["jobs"].add(job_key(job))
        jobs.add(job_key(job))
        model = job.get("_model")
        if model:
            b["models"][model] = b["models"].get(model, 0) + n
    for g in NODE_SIZES:
        by.setdefault(g, {"gpus": g, "nodes": 0, "gpu_total": 0, "jobs": set(), "models": {}})
    rows = []
    for g in sorted(by):
        b = by[g]
        rows.append({"gpus": g, "nodes": b["nodes"], "gpu_total": b["gpu_total"], "jobs": len(b["jobs"]),
                     "standard": g in NODE_SIZES,
                     "models": [{"name": k, "nodes": v} for k, v in
                                sorted(b["models"].items(), key=lambda kv: (-kv[1], kv[0]))]})
    other = [r for r in rows if not r["standard"]]
    return {
        "nodes": sum(r["nodes"] for r in rows),
        "gpus": sum(r["gpu_total"] for r in rows),
        "jobs": len(jobs),
        "by_gpus": rows,
        "other": {"nodes": sum(r["nodes"] for r in other), "gpus": sum(r["gpu_total"] for r in other)},
    }


def _small_mix(entries):
    m = _mix(entries)
    return {"nodes": m["nodes"], "gpus": m["gpus"], "jobs": m["jobs"], "by_gpus": m["by_gpus"]}


def node_composition(jobs, me, models=None):
    """My running nodes and my queued requests grouped by GPUs per worker.

    ``models`` maps a job key to the GPU model nvidia-smi reported for it; jobs without a
    sample show their spec description instead. Running nodes are also split by quota type
    and by cluster.
    """
    models = models or {}
    mine = [j for j in jobs if me and j.get("user") == me]

    def entries(which):
        out = []
        for j in mine:
            if not which(j):
                continue
            key = job_key(j)
            named = dict(j)
            named["_model"] = models.get(key) or j.get("spec_desc") or ""
            named["_model_src"] = "nvidia-smi" if models.get(key) else "spec"
            for g, n in node_gpu_pairs(j):
                out.append((named, g, n))
        return out

    run = entries(is_running)
    running = _mix(run)
    running["by_quota"] = {q: _small_mix([e for e in run if e[0].get("quota") == q]) for q in QUOTAS}
    clusters = {}
    for e in run:
        clusters.setdefault(e[0].get("cluster") or "", []).append(e)
    rows = []
    for name, es in clusters.items():
        row = _small_mix(es)
        row.update(name=name, display_name=next((e[0].get("cluster_display") for e in es
                                                 if e[0].get("cluster_display")), "") or "",
                   kind=cluster_kind(name),
                   by_quota={q: _small_mix([e for e in es if e[0].get("quota") == q]) for q in QUOTAS})
        rows.append(row)
    rows.sort(key=lambda r: (r["kind"] != "computing", -r["gpus"], r["name"]))
    running["by_cluster"] = rows
    src = {}
    for job, g, n in run:
        if job["_model"]:
            k = (job["_model"], job["_model_src"])
            cur = src.setdefault(k, {"name": job["_model"], "source": job["_model_src"], "nodes": 0, "gpus": 0})
            cur["nodes"] += n
            cur["gpus"] += g * n
    running["models"] = sorted(src.values(), key=lambda m: (-m["gpus"], m["name"]))
    queued = _mix(entries(is_queued))
    queued["by_quota"] = {q: _small_mix([e for e in entries(is_queued) if e[0].get("quota") == q])
                          for q in QUOTAS}
    return {"me": bool(me), "running": running, "queued": queued}


def history_point(jobs, me, now, afs_used=None):
    act = active_only(jobs)

    def four(js):
        c = count_block(js)
        return {"rj": c["running_jobs"], "rg": c["running_gpus"],
                "qj": c["queued_jobs"], "qg": c["queued_gpus"]}

    mine = four([j for j in act if me and j.get("user") == me])
    mine["res_g"] = _quota_gpus([j for j in act if me and j.get("user") == me], "RESERVED", is_running)
    clusters = {}
    for name in sorted({j.get("cluster") for j in act if j.get("cluster")}):
        cj = [j for j in act if j.get("cluster") == name]
        c = four(cj)
        c["spot_rg"] = _quota_gpus(cj, "SPOT", is_running)
        c["res_rg"] = _quota_gpus(cj, "RESERVED", is_running)
        c["spot_qg"] = _quota_gpus(cj, "SPOT", is_queued)
        c["res_qg"] = _quota_gpus(cj, "RESERVED", is_queued)
        clusters[name] = c
    return {"t": now, "ws": four(act), "mine": mine, "c": clusters, "afs_used": afs_used}


def waits_report(jobs, now, hours):
    """Queue-wait statistics per cluster and quota for jobs that started in the window."""
    since = now - hours * HOUR
    samples = {}
    trend = {}
    for j in started_since(jobs, since):
        c = j.get("cluster") or "?"
        w = wait_minutes(j)
        g = j.get("gpus") or 0
        per = samples.setdefault(c, {"ALL": [], "SPOT": [], "RESERVED": []})
        per["ALL"].append((w, g))
        if j.get("quota") in per:
            per[j["quota"]].append((w, g))
        hour = int(j["started"] // HOUR * HOUR)
        trend.setdefault(hour, {}).setdefault(c, []).append(w)
    clusters = {c: {q: wait_block(v) for q, v in per.items()} for c, per in sorted(samples.items())}
    trend_rows = [{"t": h, "c": {c: {"p50": r1(percentile(ws, 50)), "n": len(ws)}
                                for c, ws in sorted(per.items())}}
                  for h, per in sorted(trend.items())]
    return {"hours": hours, "clusters": clusters, "trend": trend_rows}


def _fitted(samples, min_span=6 * HOUR):
    """The least-squares line through (t, bytes) samples: ``(bytes per second, bytes at the last
    sample)``; None if too little data."""
    pts = [(t, b) for t, b in samples if b is not None]
    if len(pts) < 2 or pts[-1][0] - pts[0][0] < min_span:
        return None
    n = float(len(pts))
    mt = sum(t for t, _ in pts) / n
    mb = sum(b for _, b in pts) / n
    var = sum((t - mt) ** 2 for t, _ in pts)
    if var <= 0:
        return None
    slope = sum((t - mt) * (b - mb) for t, b in pts) / var
    return slope, mb + slope * (pts[-1][0] - mt)


def growth_per_day(samples, min_span=6 * HOUR):
    """Least-squares growth in bytes/day from (t, bytes) samples; None if too little data."""
    line = _fitted(samples, min_span)
    return None if line is None else line[0] * DAY


def _last_jump(pts, step, quota):
    """When the usage last changed suddenly: the index of the first reading after that, and by how many bytes it
    changed; ``(0, None)`` when it did not. ``pts``: (t, bytes) without a None, ``step`` see _reading_step.

    People move terabytes to the object storage in an hour. A line through the days before and after that tells
    neither how the usage grew nor how it grows now. AFS is read every few minutes, so of a rise that within JUMP_S
    counts, of a fall that within FALL_S. After a pause of the panel it is the change from one reading to the next:
    then the usual growth of these days may be as large, but no usual growth is a fall."""
    least = max((JUMP_STEPS + .5) * step, JUMP_SHARE * (quota or max((b for _, b in pts), default=0)))
    j, lows, sudden = len(pts) - 1, deque(), {}  # the readings that such a change follows, and the one at its end
    for i in range(len(pts) - 2, -1, -1):
        t, was = pts[i]
        while j > i + 1 and pts[j][0] - t > JUMP_S:
            j -= 1
        # The last of ``lows`` is the first of the lowest readings within FALL_S, those before it are the higher ones
        # that lie nearer.
        while lows and pts[lows[0]][1] >= pts[i + 1][1]:
            lows.popleft()
        lows.appendleft(i + 1)
        while len(lows) > 1 and pts[lows[-1]][0] - t > FALL_S:
            lows.pop()
        if was - pts[lows[-1]][1] > least:
            sudden[i] = lows[-1]
        elif pts[j][1] - was > least * max(1.0, (pts[j][0] - t) / DAY):
            sudden[i] = j
    if not sudden:
        return 0, None
    first = last = max(sudden)
    end = pts[sudden[last]][1]
    fell = end < pts[last][1]
    for i in sorted(sudden, reverse=True):  # it can go on for longer than that
        if pts[first][0] - pts[i][0] > JUMP_S or (pts[sudden[i]][1] < pts[i][1]) != fell:
            break
        first = i
    if fell:  # from the highest reading to the lowest one, where the line begins
        return sudden[last], end - max(b for _, b in pts[first:last + 1])
    # It begins where the new level was reached: a whole step below that belongs to the change.
    return (next(k for k in range(last + 1, len(pts)) if abs(pts[k][1] - end) <= least / JUMP_STEPS / 2.0),
            end - pts[first][1])


def _reading_step(used, text):
    """How coarse the platform gives a size, in bytes: "2.1 TB" is anything from 2.05 to 2.15."""
    m = re.match(r"\s*\d+(?:\.(\d+))?", text or "")
    number = float(m.group(0)) if m else 0
    return used / number / 10 ** max(1, len(m.group(1) or "")) if number else 0


def _pace(pts, step, min_span):
    """How fast the usage changed in the time of ``pts``: ``(probably, at least, at most)`` in bytes per second, and
    what is written at their end by the line through them (see _fitted); ``(None, None)`` while they do not tell.

    Each reading may lie half a ``step`` off, so between the first and the last one a step more or less than they say
    was written. One step in the first hours of a new panel looks like half a terabyte a day where it is a tenth of
    that, so it takes two of them, or three days: then one step is so little a day that no wrong alarm comes of it,
    and without it whoever writes little would never be told a day. The slowest pace is then a guess, as on the page
    of the storage: a quarter of the probable one."""
    line = _fitted(pts, min_span)
    if line is None or not step:
        return (line and (line[0],) * 3), (line and line[1])
    span, change = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
    if span < PACE_S and abs(change) < (PACE_STEPS - .5) * step:
        return None, None
    by, level = line
    return (by, max(by / 4.0, min(by, (change - step) / span)), max(by, (change + step) / span)), level


def _level(used, step, fitted):
    """How much is written. A reading may lie half a step off, and at the usual pace one step is worth days. Where
    within the step the usage is, the line (see _fitted) tells; going by the reading alone, the day when it is full
    would jump with every step."""
    return min(max(fitted, used - step / 2.0), used + step / 2.0)


def afs_block(row, volume_id, afs_dir, samples):
    """The usage of my directory, how it grows and when it is full, going by ``samples`` (t, bytes) of the last days.

    ``growth_bytes_per_day`` and ``days_to_full`` are None when too little is known. The platform gives the usage
    in steps (``step_bytes``), which are days apart, so that takes a while (see _pace). ``level_bytes`` is what is
    probably written (see _level), and the day goes by that. ``full_from`` is when it is full if there is already half
    a step more than the reading says and it grows as fast as the readings allow, and ``full_to`` if there is half a
    step less and it grows as slowly. When the usage has changed suddenly (see _last_jump), by ``jump_bytes``, all of
    this goes by the readings from ``growth_since`` on, and there is nothing to tell before a day of them; both are
    None otherwise."""
    if not row:
        return None
    used, quota = row.get("used_bytes"), row.get("quota_bytes")
    step = None if used is None else _reading_step(used, row.get("used_text"))
    pts = [(t, b) for t, b in samples if b is not None]
    begin, jump = _last_jump(pts, step or 0, quota)
    pace, fitted = _pace(pts[begin:], step, 6 * HOUR if jump is None else DAY)
    pct, level, days, full = None, None, None, (None, None)
    if used is not None and quota:
        # As exact as it is: whoever prints it rounds it. Rounded twice, 95.45 would be 96.
        pct = round(100.0 * used / quota, 3)
        if pace and pace[0] > 0:
            level = used if used >= quota else _level(used, step, fitted)
            days = r1(max(0.0, quota - level) / pace[0] / DAY)
            if used < quota:
                full = [int(pts[-1][0] + max(0.0, quota - used - more) / by)
                        for more, by in ((step / 2.0, pace[2]), (-step / 2.0, pace[1]))]
    return {
        "volume_id": volume_id,
        "dir": row.get("dir") or afs_dir,
        "used_bytes": used,
        "quota_bytes": quota,
        "used_text": row.get("used_text"),
        "quota_text": row.get("quota_text"),
        "used_files": row.get("used_files"),
        "files_quota": row.get("files_quota"),
        "state": row.get("state"),
        "used_pct": pct,
        "step_bytes": None if step is None else int(step),
        "level_bytes": None if level is None else int(level),
        "growth_bytes_per_day": None if pace is None else int(pace[0] * DAY),
        "growth_since": None if jump is None else int(pts[begin][0]),
        "jump_bytes": None if jump is None else int(jump),
        "days_to_full": days,
        "full_from": full[0],
        "full_to": full[1],
    }
