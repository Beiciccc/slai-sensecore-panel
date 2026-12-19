"""Pure functions that turn normalized jobs into the numbers shown on the panel.

Every function takes ``now`` explicitly and has no side effects.
"""

import math

from .model import ACTIVE_PHASES, end_time, job_key, node_gpu_pairs

HIST_EDGES = (0, 5, 15, 30, 60, 120, 240, 480)
QUOTAS = ("SPOT", "RESERVED")
DAY = 86400.0
HOUR = 3600.0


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
    return {"n": len(values), "p50": r1(percentile(values, 50)), "p90": r1(percentile(values, 90))}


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


def _blank_counts():
    return {"running_jobs": 0, "running_gpus": 0, "queued_jobs": 0, "queued_gpus": 0,
            "starting_jobs": 0, "starting_gpus": 0, "recovering_jobs": 0}


def count_block(jobs):
    c = _blank_counts()
    for j in jobs:
        p, g = j.get("phase"), j.get("gpus") or 0
        if p == "running":
            c["running_jobs"] += 1
            c["running_gpus"] += g
        elif p == "queued":
            c["queued_jobs"] += 1
            c["queued_gpus"] += g
        elif p == "starting":
            c["starting_jobs"] += 1
            c["starting_gpus"] += g
        elif p == "recovering":
            c["recovering_jobs"] += 1
    return c


def _quota_gpus(jobs, quota, phase):
    return sum(j.get("gpus") or 0 for j in jobs if j.get("quota") == quota and j.get("phase") == phase)


def active_only(jobs):
    return [j for j in jobs if j.get("phase") in ACTIVE_PHASES]


def summarize_ws(jobs):
    act = active_only(jobs)
    s = count_block(act)
    s["active_users"] = len({j.get("user") for j in act if j.get("user")})
    s["spot_running_gpus"] = _quota_gpus(act, "SPOT", "running")
    s["reserved_running_gpus"] = _quota_gpus(act, "RESERVED", "running")
    s["spot_queued_gpus"] = _quota_gpus(act, "SPOT", "queued")
    s["reserved_queued_gpus"] = _quota_gpus(act, "RESERVED", "queued")
    return s


def reserved_occupied_gpus(jobs, me):
    """My RESERVED GPUs that are held right now (running, starting or recovering)."""
    return sum(j.get("gpus") or 0 for j in jobs
               if j.get("user") == me and j.get("quota") == "RESERVED"
               and j.get("phase") in ("running", "starting", "recovering"))


def summarize_mine(jobs, me, now, reserved_quota):
    mine = [j for j in jobs if me and j.get("user") == me]
    act = active_only(mine)
    c = count_block(act)
    since = now - DAY
    return {
        "running_jobs": c["running_jobs"],
        "running_gpus": c["running_gpus"],
        "queued_jobs": c["queued_jobs"],
        "queued_gpus": c["queued_gpus"],
        "starting_jobs": c["starting_jobs"],
        "reserved_running_gpus": _quota_gpus(act, "RESERVED", "running"),
        "reserved_quota_gpus": reserved_quota,
        "spot_running_gpus": _quota_gpus(act, "SPOT", "running"),
        "gpu_hours_24h": r2(sum(gpu_hours(j, since, now, now) for j in mine)),
        "finished_24h": sum(1 for j in mine if j.get("phase") == "succeeded" and ended_since(j, since)),
        "failed_24h": sum(1 for j in mine if j.get("phase") == "failed" and ended_since(j, since)),
        "maybe_preempted_24h": sum(1 for j in mine if j.get("maybe_preempted") and ended_since(j, since)),
    }


def cluster_kind(name):
    return "debug" if "debug" in (name or "") else "computing"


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
        queued = [j for j in ca if j.get("phase") == "queued" and j.get("created") is not None]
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
                         "jobs_24h": 0, "gpu_hours_24h": 0.0, "failed_24h": 0}
        p, g = j.get("phase"), j.get("gpus") or 0
        if p == "running":
            r["running_jobs"] += 1
            r["running_gpus"] += g
        elif p == "queued":
            r["queued_jobs"] += 1
            r["queued_gpus"] += g
        if j.get("created") is not None and j["created"] >= since:
            r["jobs_24h"] += 1
        r["gpu_hours_24h"] += gpu_hours(j, since, now, now)
        if p == "failed" and ended_since(j, since):
            r["failed_24h"] += 1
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

    def entries(phase):
        out = []
        for j in mine:
            if j.get("phase") != phase:
                continue
            key = job_key(j)
            named = dict(j)
            named["_model"] = models.get(key) or j.get("spec_desc") or ""
            named["_model_src"] = "nvidia-smi" if models.get(key) else "spec"
            for g, n in node_gpu_pairs(j):
                out.append((named, g, n))
        return out

    run = entries("running")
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
    queued = _mix(entries("queued"))
    queued["by_quota"] = {q: _small_mix([e for e in entries("queued") if e[0].get("quota") == q])
                          for q in QUOTAS}
    return {"me": bool(me), "running": running, "queued": queued}


def history_point(jobs, me, now, afs_used=None):
    act = active_only(jobs)

    def four(js):
        c = count_block(js)
        return {"rj": c["running_jobs"], "rg": c["running_gpus"],
                "qj": c["queued_jobs"], "qg": c["queued_gpus"]}

    mine = four([j for j in act if me and j.get("user") == me])
    mine["res_g"] = sum(j.get("gpus") or 0 for j in act if me and j.get("user") == me
                        and j.get("quota") == "RESERVED" and j.get("phase") == "running")
    clusters = {}
    for name in sorted({j.get("cluster") for j in act if j.get("cluster")}):
        cj = [j for j in act if j.get("cluster") == name]
        c = four(cj)
        c["spot_rg"] = _quota_gpus(cj, "SPOT", "running")
        c["res_rg"] = _quota_gpus(cj, "RESERVED", "running")
        c["spot_qg"] = _quota_gpus(cj, "SPOT", "queued")
        c["res_qg"] = _quota_gpus(cj, "RESERVED", "queued")
        clusters[name] = c
    return {"t": now, "ws": four(act), "mine": mine, "c": clusters, "afs_used": afs_used}


def _mean_tree(dicts):
    """Average nested numeric dicts; a key missing from a dict counts as 0."""
    keys = []
    for d in dicts:
        for k in d:
            if k not in keys:
                keys.append(k)
    out = {}
    for k in keys:
        vals = [d.get(k) for d in dicts]
        if any(isinstance(v, dict) for v in vals):
            out[k] = _mean_tree([v if isinstance(v, dict) else {} for v in vals])
        else:
            out[k] = r2(sum(v or 0 for v in vals) / len(dicts))
    return out


def downsample(points, max_points=600):
    """Bucket points by time into at most ``max_points`` averaged points."""
    if len(points) <= max_points:
        return list(points)
    t0, t1 = points[0]["t"], points[-1]["t"]
    width = (t1 - t0) / float(max_points) or 1.0
    buckets = {}
    for p in points:
        idx = min(int((p["t"] - t0) / width), max_points - 1)
        buckets.setdefault(idx, []).append(p)
    out = []
    for idx in sorted(buckets):
        group = buckets[idx]
        afs = [p.get("afs_used") for p in group if p.get("afs_used") is not None]
        out.append({
            "t": r1(sum(p["t"] for p in group) / len(group)),
            "ws": _mean_tree([p.get("ws") or {} for p in group]),
            "mine": _mean_tree([p.get("mine") or {} for p in group]),
            "c": _mean_tree([p.get("c") or {} for p in group]),
            "afs_used": int(sum(afs) / len(afs)) if afs else None,
        })
    return out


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


def growth_per_day(samples, min_span=6 * HOUR):
    """Least-squares growth in bytes/day from (t, bytes) samples; None if too little data."""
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
    return slope * DAY


def afs_growth(samples, min_span=6 * HOUR):
    """Growth of the AFS usage in bytes/day (see growth_per_day)."""
    return growth_per_day(samples, min_span)


def afs_block(row, volume_id, afs_dir, samples):
    if not row:
        return None
    used, quota = row.get("used_bytes"), row.get("quota_bytes")
    pct = r1(100.0 * used / quota) if used is not None and quota else None
    growth = afs_growth(samples)
    days = None
    if growth and growth > 0 and used is not None and quota:
        days = r1(max(0.0, quota - used) / growth)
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
        "growth_bytes_per_day": int(growth) if growth is not None else None,
        "days_to_full": days,
    }
