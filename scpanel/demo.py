"""Demo mode: a synthetic workspace served in exactly the formats ``sco`` prints.

The world is a pure function of a fixed seed and the current time, so it keeps
moving while the panel runs and stays continuous across restarts. ``FakeSco``
only replaces the low-level process execution; all real parsers still run.
"""

import base64
import hashlib
import http.client
import io
import json
import math
import random
import re
import time
import urllib.error
import urllib.parse
from xml.sax.saxutils import escape as xml_escape

from .aoss import Credentials

from .metrics import history_point
from .model import normalize_job, parse_time
from .sco import (ACTIVE_STATES, GPU_QUERY_SCRIPT, MARK_APPS, MARK_BEGIN, MARK_END, MARK_GPU, MARK_NO_SMI,
                  Sco, ScoError, parse_size)

DEMO_WORKSPACE = "demo-ws"
DEMO_VOLUME = "11111111-2222-4333-8444-555555555555"
DEMO_ME = "L900000001"
ZONE = "cn-demo-1"
# sco prints table times in the local zone of the machine it runs on, with the offset;
# the demo prints them as a machine on China Standard Time would.
TABLE_TZ = (8 * 3600, "+0800 CST")
TENANT = "00000000-0000-4000-8000-000000000000"
SEED = 20261207
ANCHOR = 1764547200.0  # fixed origin of the simulation grid
SLOT = 300.0
HOUR = 3600.0
DAY = 86400.0
LOOKBACK = 80 * HOUR
ARRIVALS_PER_HOUR = 14.0
MAX_MESSAGE = 4194304

USERS = (("L900000001", 0.22), ("L900000002", 0.24), ("L900000003", 0.18),
         ("L900000004", 0.16), ("L900000005", 0.12), ("L900000006", 0.08))

# name, display name, arrival weight, typical SPOT wait in minutes
CLUSTERS = (
    ("gpu-cluster-a", "gpu_cluster_a", 0.40, 80.0),
    ("gpu-cluster-b", "gpu_cluster_b", 0.36, 190.0),
    ("debug-cluster-a", "debug_cluster_a", 0.14, 4.0),
    ("debug-mig-cluster-a", "debug_mig_cluster_a", 0.10, 3.0),
)

# spec id, description, gpus per replica, cpu, memory GiB, mig slices
GPU_SPECS = {
    1: ("N6lS.Iu.I10.1", "1XN6lS-80GB", 1, 22, 230, 0),
    2: ("N6lS.Iu.I10.2.28c396g", "2XN6lS-80GB", 2, 28, 396, 0),
    4: ("N6lS.Iu.I10.4", "4XN6lS-80GB", 4, 88, 920, 0),
    8: ("N6lS.Iu.I10.8", "8XN6lS-80GB", 8, 176, 1840, 0),
}
DEBUG_GPU = ("N6lS.Iu.I10.1.8c128g", "1XN6lS-80GB", 1, 8, 128, 0)
DEBUG_CPU = ("N6lS.Iu.I10.2c8g", "0XN6lS-80GB", 0, 2, 7, 0)
MIG_SPEC = ("N6lv.Iu.I10.3g40g", "1Xn6lv-3g-40g-40GB", 0, 8, 128, 1)

PREFIXES = ("exp", "sft", "rl", "eval", "sweep", "ablation", "pretrain", "probe")
GPU_NAME = "NVIDIA H100 80GB HBM3"
GPU_MEM_MIB = 81559
MIG_MEM_MIB = 40192
# How a demo job uses its GPUs: busy, bursty (readings jump between 0 and high, like a
# real data-loading pause), idle (nothing loaded) or stalled (memory held, no compute).
GPU_BEHAVIOURS = (("busy", 0.70), ("bursty", 0.12), ("idle", 0.10), ("stalled", 0.08))
IMAGE = "registry.example.com/demo/ngc-pytorch:25.06-cu12.9-py3.12-ubuntu24.04"

# AOSS demo: an obviously fake AccessKey (the demo never reads a credentials file) and two
# buckets that grow over a cycle and are cleaned up at its end. demo-archive holds more
# objects than the default page cap lists, and demo-locked refuses every listing, as a
# tenant that forbids reads from the public network does.
AOSS_KEY_ID = "DEMOAOSSKEYID000"
AOSS_SECRET = "demo-secret-not-a-real-key"
AOSS_CYCLE = 45 * DAY
AOSS_LOCKED = "demo-locked"
# bucket -> folders [(name, weight, typical MiB, file suffix)], objects at the start of a
# cycle, objects added over a cycle
AOSS_BUCKETS = {
    "demo-bucket": ((("project-a/", 0.34, 180.0, ".safetensors"), ("project-b/", 0.22, 60.0, ".pt"),
                     ("datasets/", 0.28, 24.0, ".jsonl"), ("shared/", 0.10, 8.0, ".tar"),
                     ("中文 资料/", 0.04, 2.0, ".md")), 9000, 6000),
    "demo-archive": ((("checkpoints/", 0.55, 900.0, ".pt"), ("logs/", 0.30, 0.4, ".log"),
                      ("exports/", 0.15, 30.0, ".parquet")), 41000, 9000),
}


def _rng(*parts):
    key = ("%d|" % SEED + "|".join(str(p) for p in parts)).encode()
    return random.Random(int.from_bytes(hashlib.sha256(key).digest()[:8], "big"))


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(t)))


def _letters(rng, n):
    return "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(n))


def _hex(rng, n):
    return "".join(rng.choice("0123456789abcdef") for _ in range(n))


def _weighted(rng, items):
    x = rng.random() * sum(w for _, w in items)
    for value, w in items:
        x -= w
        if x <= 0:
            return value
    return items[-1][0]


def _poisson(rng, lam):
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _local_phase(t):
    """Angle of the local (UTC+8) time of day; sin(angle - pi/2) peaks at noon."""
    return 2 * math.pi * ((t + 8 * HOUR) % DAY) / DAY


def queue_load(t, cluster_index):
    """Multiplier on queue waits: a daily cycle plus a slow multi-day drift."""
    daily = 1 + 0.6 * math.sin(_local_phase(t) - math.pi / 2)
    drift = 1 + 0.4 * math.sin(2 * math.pi * (t - ANCHOR) / (3.3 * DAY) + cluster_index)
    return max(0.15, daily * drift)


class DemoJob:
    __slots__ = ("name", "display", "user", "cluster", "cluster_display", "quota", "spec",
                 "replicas", "created", "start", "end", "end_state", "cancel_at", "deleted_at",
                 "uid")

    def state_at(self, now):
        """(state, start, complete, suspend, update, ready) at ``now``; None if not visible."""
        if now < self.created or (self.deleted_at is not None and now >= self.deleted_at):
            return None
        if self.cancel_at is not None:
            if now >= self.cancel_at:
                return ("SUSPENDED", None, None, self.cancel_at, self.cancel_at, 0)
            return ("STARTING", None, None, None, self.created + 1, 0)
        if now < self.start - 45:
            return ("STARTING", None, None, None, self.created + 1, 0)
        if now < self.start:
            return ("STARTING", None, None, None, self.start - 45, self.replicas)
        if now < self.end:
            return ("RUNNING", self.start, None, None, self.start, self.replicas)
        if self.end_state == "SUSPENDED":
            return ("SUSPENDED", self.start, None, self.end, self.end, 0)
        return (self.end_state, self.start, self.end, None, self.end, self.replicas)


class DemoWorld:
    def __init__(self):
        self._slots = {}
        self._reserved = {}

    # ---------------------------------------------------------- generation

    def _make_job(self, rng, created):
        job = DemoJob()
        job.created = created
        job.user = _weighted(rng, USERS)
        ci = _weighted(rng, [(i, c[2]) for i, c in enumerate(CLUSTERS)])
        job.cluster, job.cluster_display, _, base_wait = CLUSTERS[ci]
        debug = "debug" in job.cluster
        gpus = 1
        if job.cluster.startswith("debug-mig"):
            job.spec = MIG_SPEC
        elif debug:
            job.spec = DEBUG_GPU if rng.random() < 0.7 else DEBUG_CPU
        else:
            gpus = rng.choice((1, 1, 1, 1, 2, 2, 4, 8))
            job.spec = GPU_SPECS[gpus]
        job.replicas = 2 if gpus == 8 and rng.random() < 0.3 else 1
        reserved = (debug and rng.random() < 0.3) or (not debug and gpus == 1 and rng.random() < 0.1)
        if reserved and job.user == DEMO_ME:
            reserved = False  # my standard GPU is used by the chain in _reserved_block
        job.quota = "RESERVED" if reserved else "SPOT"
        if reserved:
            wait = rng.uniform(10, 90)
        else:
            mean = base_wait * queue_load(created, ci) * (1 + 0.35 * math.log(max(gpus, 1), 2))
            wait = min(rng.expovariate(1.0 / (mean * 60)), 14 * HOUR)
        job.start = created + max(20.0, wait)
        if debug:
            dur = rng.uniform(10, 120) * 60
        else:
            dur = min(rng.lognormvariate(math.log(140 * 60), 0.9), 18 * HOUR)
        job.cancel_at = None
        r = rng.random()
        if job.quota == "SPOT" and r < 0.06:
            job.cancel_at = created + max(60.0, wait * rng.uniform(0.2, 0.9))
            job.end, job.end_state = job.cancel_at, "SUSPENDED"
        elif job.quota == "SPOT" and r < 0.13:
            job.end, job.end_state = job.start + dur * rng.uniform(0.05, 0.9), "FAILED"
        elif job.quota == "SPOT" and r < 0.17:
            job.end, job.end_state = job.start + rng.uniform(1, 12) * 60, "FAILED"
        elif r < 0.22:
            job.end, job.end_state = job.start + dur * rng.uniform(0.1, 0.8), "SUSPENDED"
        elif r < 0.25:
            job.end, job.end_state = job.start + rng.uniform(2, 30) * 60, "FAILED"
        else:
            job.end, job.end_state = job.start + dur, "SUCCEEDED"
        job.deleted_at = job.end + 15 * 60 if rng.random() < 0.05 else None
        if rng.random() < 0.03:
            job.name = "run-%s-%02d" % (_letters(rng, 5), rng.randint(0, 99))
        else:
            job.name = "pt-" + _letters(rng, 8)
        job.display = "%s-%s" % (rng.choice(PREFIXES), _hex(rng, 4))
        job.uid = _hex(rng, 32)
        return job

    def _slot(self, k):
        jobs = self._slots.get(k)
        if jobs is None:
            t0 = ANCHOR + k * SLOT
            rng = _rng("slot", k)
            lam = ARRIVALS_PER_HOUR * (1 + 0.5 * math.sin(_local_phase(t0) - math.pi / 2)) * SLOT / HOUR
            jobs = [self._make_job(rng, t0 + rng.uniform(0, SLOT)) for _ in range(_poisson(rng, lam))]
            self._slots[k] = jobs
        return jobs

    def _reserved_block(self, b):
        """My standard-quota job chain: one 1-GPU job per 3-hour block, with gaps."""
        if b in self._reserved:
            return self._reserved[b]
        rng = _rng("reserved", b)
        jobs = []
        if rng.random() < 0.8:
            t0 = ANCHOR + b * 3 * HOUR
            job = DemoJob()
            job.created = t0 + rng.uniform(0, 20 * 60)
            job.user = DEMO_ME
            job.cluster, job.cluster_display = CLUSTERS[0][0], CLUSTERS[0][1]
            job.spec = GPU_SPECS[1]
            job.replicas = 1
            job.quota = "RESERVED"
            job.start = job.created + rng.uniform(15, 60)
            job.end = t0 + 3 * HOUR - rng.uniform(0, 25 * 60)
            job.end_state = "FAILED" if rng.random() < 0.05 else "SUCCEEDED"
            job.cancel_at = None
            job.deleted_at = None
            job.name = "pt-" + _letters(rng, 8)
            job.display = "%s-%s" % (rng.choice(("grpo", "sft", "dpo", "eval")), _hex(rng, 4))
            job.uid = _hex(rng, 32)
            jobs.append(job)
        self._reserved[b] = jobs
        return jobs

    def _my_block(self, b):
        """My multi-GPU spot jobs: a few per 6-hour block (2-, 4- and 8-GPU workers, some
        with two workers), so the node composition has more than single-GPU nodes."""
        key = ("mine", b)
        if key in self._reserved:
            return self._reserved[key]
        rng = _rng("mine-block", b)
        t0 = ANCHOR + b * 6 * HOUR
        jobs = []
        for k, (gpus, replicas) in enumerate(rng.sample(((8, 2), (8, 1), (4, 1), (4, 2), (2, 1), (2, 1)), 3)):
            job = DemoJob()
            job.created = t0 + rng.uniform(0, 4.5 * HOUR)
            job.user = DEMO_ME
            job.cluster, job.cluster_display = CLUSTERS[k % 2][0], CLUSTERS[k % 2][1]
            job.spec = GPU_SPECS[gpus]
            job.replicas = replicas
            job.quota = "SPOT"
            job.start = job.created + rng.uniform(4, 70) * 60
            job.end = job.start + rng.uniform(2.5, 7) * HOUR
            job.end_state = "SUCCEEDED" if rng.random() < 0.85 else "FAILED"
            job.cancel_at = None
            job.deleted_at = None
            job.name = "pt-" + _letters(rng, 8)
            job.display = "%s-%s" % (rng.choice(("pretrain", "grpo", "sft", "rm")), _hex(rng, 4))
            job.uid = _hex(rng, 32)
            jobs.append(job)
        self._reserved[key] = jobs
        return jobs

    def jobs(self, now):
        """All jobs created within the lookback window (visible or not)."""
        first = int((now - LOOKBACK - ANCHOR) // SLOT)
        last = int((now - ANCHOR) // SLOT)
        for k in [k for k in self._slots if k < first - 12]:
            del self._slots[k]
        out = []
        for k in range(first, last + 1):
            out.extend(self._slot(k))
        for b in range(int((now - LOOKBACK - ANCHOR) // (3 * HOUR)), int((now - ANCHOR) // (3 * HOUR)) + 1):
            out.extend(self._reserved_block(b))
        for b in range(int((now - LOOKBACK - ANCHOR) // (6 * HOUR)), int((now - ANCHOR) // (6 * HOUR)) + 1):
            out.extend(self._my_block(b))
        return out

    def find(self, name, now):
        for job in self.jobs(now):
            if job.name == name:
                return job
        return None

    # ------------------------------------------------------------ records

    def raw_job(self, job, st, describe=False, light=False):
        state, start, complete, suspend, update, ready = st
        spec_id, desc, gpus, cpu, mem, mig = job.spec
        req = {"cpu": str(cpu), "memory": str(mem)}
        if gpus:
            req["device"] = str(gpus)
            req["nvidia.com/gpu"] = str(gpus)
        if mig:
            req["nvidia.com/mig-3g.40gb"] = str(mig)
        if light:
            script = ""
        else:
            payload = ("python train.py --config configs/%s.yaml --run %s\n" % (job.display, job.name)) * 120
            script = "echo %s | base64 -d > /tmp/job.sh;bash /tmp/job.sh" % (
                base64.b64encode(payload.encode()).decode())
        rec = {
            "async_checkpoint": {"max_ckpt_rounds": 0},
            "create_time": _iso(job.created),
            "display_name": job.display,
            "env": [{"key": "SC_PREFER_SHORT", "value": "redacted"},
                    {"key": "WANDB_MODE", "value": "offline"}],
            "fault_tolerance": {"backoff_limit": 0, "rules": []},
            "fine_tuning_specs": "",
            "framework": "PYTORCH",
            "id": "/subscriptions/%s/resourceGroups/default/zones/%s/workspaces/%s/trainingJobs/%s" % (
                TENANT, ZONE, DEMO_WORKSPACE, job.name),
            "lme": {"current_retries": 0, "enable_checker": False, "enable_health_monitor": False,
                    "enable_warmingup": False, "max_retries": 0},
            "mount": [{"access_mode": "VOLUME_ACCESS_MODE_UNSPECIFIED", "endpoint": "", "id": DEMO_VOLUME,
                       "mount_options": "", "mount_path": "/mnt/afs", "name": "", "region": "",
                       "subdir": "/" + job.user, "type": "PV_AFS", "zone": ZONE}],
            "name": job.name,
            "ownership": {"requestor_id": "", "tenant_id": TENANT,
                          "user_id": "00000000-0000-4000-8000-%012d" % int(job.user[1:]),
                          "user_name": job.user},
            "resource_group_name": "default",
            "resource_pool": {"display_name": job.cluster_display, "name": job.cluster,
                              "vpc_id": "00000000-0000-4000-8000-00000000000a", "zone": ZONE},
            "roles": [{"image_path": IMAGE, "name": "Worker",
                       "resource_spec": [{"description": desc, "limits": dict(req), "name": spec_id,
                                          "replicas": ready, "requests": req}],
                       "startup_script": script, "total_replicas": job.replicas}],
            "root_mapping": False,
            "scheduling": {"priority": "NORMAL", "quota_type": job.quota,
                           "scoring_strategy": {"type": "LEAST_ALLOCATED"}},
            "ssh": {"auto_key_setup": False, "config_mount_path": ""},
            "state": state,
            "subscription_name": TENANT,
            "tensorboard": {"log_path": ""},
            "uid": job.uid,
            "update_time": _iso(update),
            "workspace_name": DEMO_WORKSPACE,
            "zone": ZONE,
        }
        if start is not None:
            rec["start_time"] = _iso(start)
        if complete is not None:
            rec["complete_time"] = _iso(complete)
        if suspend is not None:
            rec["suspend_time"] = _iso(suspend)
        if describe:
            rec["AdditionalProperties"] = {}
        return rec

    def worker_name(self, job, i):
        return "pt-%s-worker-%d" % (job.uid, i)

    def smi_output(self, job, worker, now):
        """What the constant nvidia-smi query prints in one worker, as a terminal shows it."""
        spec_id, desc, gpus, cpu, mem, mig = job.spec
        bucket = int(now // SLOT)
        rng = _rng("smi", job.uid, worker, bucket)
        behaviour = _weighted(_rng("smi-kind", job.uid), GPU_BEHAVIOURS)
        lines = ["Connecting to %s ..." % worker, "root@%s:/workspace# %s" % (worker, GPU_QUERY_SCRIPT),
                 MARK_BEGIN]
        if not gpus and not mig:
            lines += [MARK_NO_SMI, MARK_END, "root@%s:/workspace# exit" % worker, "exit"]
            return "\r\n".join(lines) + "\r\n"
        count = gpus or 1
        uuids = ["GPU-%s-%s-%s-%s-%s" % (_hex(r, 8), _hex(r, 4), _hex(r, 4), _hex(r, 4), _hex(r, 12))
                 for r in [_rng("uuid", job.uid, worker, i) for i in range(count)]]
        total = MIG_MEM_MIB if mig else GPU_MEM_MIB
        base = []
        for i in range(count):
            if behaviour == "idle":
                used, util, power, temp = rng.randint(300, 1800), (0, 2), rng.uniform(68, 92), rng.randint(29, 37)
            elif behaviour == "stalled":
                used, util, power, temp = int(total * rng.uniform(0.6, 0.85)), (0, 1), rng.uniform(95, 140), rng.randint(33, 42)
            elif behaviour == "bursty":
                used, util, power, temp = int(total * rng.uniform(0.55, 0.8)), (0, 95), rng.uniform(250, 520), rng.randint(45, 66)
            else:
                lo = rng.uniform(55, 85)
                used, util, power, temp = (int(total * rng.uniform(0.55, 0.95)), (lo, min(100, lo + 15)),
                                           rng.uniform(380, 690), rng.randint(52, 78))
            base.append((used, util, power, temp))
        lines.append(MARK_GPU)
        for _ in range(6):
            for i, (used, (u0, u1), power, temp) in enumerate(base):
                if behaviour == "bursty":
                    u = 0 if rng.random() < 0.4 else rng.randint(70, 98)
                else:
                    u = int(round(rng.uniform(u0, u1)))
                if mig:
                    util_text, memu_text, power_text = "[N/A]", "[N/A]", "[N/A]"
                else:
                    util_text = str(u)
                    memu_text = str(int(u * rng.uniform(0.3, 0.6)))
                    power_text = "%.2f" % (power * rng.uniform(0.95, 1.05))
                lines.append("%d, %s, %s, %s, %s, %d, %d, %d, %s, %s" % (
                    i, GPU_NAME, uuids[i], util_text, memu_text, used, total, temp, power_text,
                    "[N/A]" if mig else "700.00"))
        lines.append(MARK_APPS)
        if behaviour != "idle":
            for i, (used, _, _, _) in enumerate(base):
                parts = rng.randint(1, 3)
                left = used
                for k in range(parts):
                    share = left if k == parts - 1 else int(left * rng.uniform(0.3, 0.6))
                    left -= share
                    lines.append("%s, %d, %d" % (uuids[i], rng.randint(200, 600000), share))
        lines += [MARK_END, "root@%s:/workspace# exit" % worker, "exit"]
        return "\r\n".join(lines) + "\r\n"

    def cci_apps(self, now):
        """About fifteen apps from the last few days; states change hour by hour."""
        apps = []
        day = int((now - ANCHOR) // DAY)
        for d in range(day - 3, day + 1):
            rng = _rng("cci-day", d)
            for i in range(4):
                created = ANCHOR + d * DAY + rng.uniform(0, DAY)
                if created > now:
                    continue
                cluster = CLUSTERS[rng.choice((0, 2, 2, 3, 3, 1))]
                if cluster[0].startswith("debug-mig"):
                    spec = (MIG_SPEC[1], 1, rng.choice((2, 4, 8)), rng.choice((32, 64, 128)))
                elif cluster[0].startswith("debug"):
                    spec = rng.choice(((DEBUG_CPU[1], 0, 2, 8), (DEBUG_GPU[1], 1, 8, 128)))
                else:
                    spec = (GPU_SPECS[1][1], 1, rng.choice((8, 22)), rng.choice((128, 230)))
                tag = _hex(rng, 8)
                if rng.random() < 0.15:
                    display = "notebook-%s-analysis-%s" % (rng.choice(("long-context", "reward-model")), tag[:4])
                else:
                    display = "%s-%s" % (rng.choice(("app", "app", "gpu-dev")), tag[:4])
                user = _weighted(rng, USERS)
                srng = _rng("cci-state", d, i, int(now // HOUR))
                r = srng.random()
                state = "RUNNING" if r < 0.3 else ("PROGRESSING" if r < 0.36 else "SUSPENDED")
                apps.append({"name": "app-" + tag, "display": display, "cluster": cluster,
                             "spec": spec, "user": user, "created": created + rng.random(),
                             "state": state})
        apps.sort(key=lambda a: a["created"], reverse=True)
        return apps

    def afs_usage(self, now):
        """Slowly growing usage that drops back now and then (a cleanup)."""
        tb = 1024.0 ** 4
        frac = ((now - ANCHOR) / (30 * DAY)) % 1.0
        used = (1.25 + 0.92 * frac) * tb
        files = int(2.6e6 + 1.4e6 * frac)
        return used, 2.2 * tb, files


def _afs_text_bytes(value):
    """Round to the 0.1 TB precision the real AFS listing shows."""
    return parse_size("%.1f TB" % (value / 1024.0 ** 4))


def seed_history(store, world, me, now, hours=24, step=300):
    """Give an empty demo database past samples so the trend charts are not blank."""
    if store.history_since(now - hours * HOUR):
        return 0
    count = 0
    for i in range(int(hours * HOUR // step), 0, -1):
        t = now - i * step
        jobs = []
        for job in world.jobs(t):
            st = job.state_at(t)
            if st is not None and st[0] in ACTIVE_STATES:
                jobs.append(normalize_job(world.raw_job(job, st, light=True), me, t))
        used = _afs_text_bytes(world.afs_usage(t)[0])
        store.add_history(history_point(jobs, me, t, used))
        count += 1
    for i in range(7 * 24, 0, -1):
        t = now - i * HOUR
        used, quota, _ = world.afs_usage(t)
        store.add_afs_sample(t, _afs_text_bytes(used), _afs_text_bytes(quota))
    return count


# ------------------------------------------------------------------ AOSS

def demo_aoss_credentials(cfg=None):
    return Credentials(AOSS_KEY_ID, AOSS_SECRET)


class DemoAoss:
    """The objects of the demo buckets: a pure function of the bucket and the time."""

    def __init__(self):
        self._tables = {}

    def _table(self, bucket):
        tab = self._tables.get(bucket)
        if tab is None:
            folders, base, added = AOSS_BUCKETS[bucket]
            rng = _rng("aoss", bucket)
            weights = [(i, f[1]) for i, f in enumerate(folders)]
            which, sizes, cum = [], [], [0]
            for i in range(base + added):
                k = -1 if i % 997 == 0 else _weighted(rng, weights)  # a few files at the top level
                mib = 0.05 if k < 0 else folders[k][2]
                size = max(1, int(mib * 1048576 * rng.lognormvariate(0, 0.8)))
                which.append(k)
                sizes.append(size)
                cum.append(cum[-1] + size)
            tab = self._tables[bucket] = (folders, which, sizes, cum)
        return tab

    @staticmethod
    def count(bucket, now):
        _, base, added = AOSS_BUCKETS[bucket]
        frac = ((now - ANCHOR) / AOSS_CYCLE) % 1.0
        return base + int(added * frac)

    def key(self, bucket, i):
        folders, which, _, _ = self._table(bucket)
        k = which[i]
        if k < 0:
            return "manifest-%06d.json" % i
        name, _, _, suffix = folders[k]
        return "%srun-%04d/part-%06d%s" % (name, i // 250, i, suffix)

    def size(self, bucket, i):
        return self._table(bucket)[2][i]

    def totals(self, bucket, n):
        """Bytes of the first ``n`` objects (the ones a scan of ``n`` objects lists)."""
        return self._table(bucket)[3][n]


class _Reply(io.BytesIO):
    def __init__(self, body, status=200):
        io.BytesIO.__init__(self, body)
        self.status = status
        self.headers = http.client.HTTPMessage()

    def getcode(self):
        return self.status


def _s3_error(url, status, code, message):
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>%s</Code><Message>%s</Message>'
            '<Resource>/</Resource><RequestId>DEMO0000000000</RequestId></Error>' % (code, message))
    return urllib.error.HTTPError(url, status, message, http.client.HTTPMessage(), io.BytesIO(body.encode("utf-8")))


class FakeAossOpener:
    """Stands in for the HTTPS opener in demo mode: answers ListObjectsV2 from DemoAoss in the
    XML that AOSS sends, so the real signing, parsing and paging code runs."""

    def __init__(self, world=None, clock=time.time, latency=0.0):
        self.world = world or DemoAoss()
        self.clock = clock
        self.latency = latency
        self.requests = []

    def open(self, req, data=None, timeout=None):
        url = req.full_url
        self.requests.append(url)
        if self.latency:
            time.sleep(self.latency)
        parts = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        path = parts.path.strip("/")
        bucket = path.split("/", 1)[0] if path else (parts.hostname or "").split(".", 1)[0]
        auth = req.get_header("Authorization") or ""
        if not auth.startswith("AWS4-HMAC-SHA256 Credential=%s/" % AOSS_KEY_ID):
            raise _s3_error(url, 403, "InvalidAccessKeyId", "The Access Key Id you provided does not exist.")
        if bucket == AOSS_LOCKED:
            raise _s3_error(url, 403, "AccessDenied", "Access Denied.")
        if bucket not in AOSS_BUCKETS:
            raise _s3_error(url, 404, "NoSuchBucket", "The specified bucket does not exist")
        if q.get("list-type") != "2":
            raise _s3_error(url, 400, "InvalidArgument", "list-type must be 2")
        try:
            start = int(base64.urlsafe_b64decode(q.get("continuation-token", "") + "==").decode() or 0)
            max_keys = max(1, min(1000, int(q.get("max-keys") or 1000)))
        except (ValueError, UnicodeDecodeError):
            raise _s3_error(url, 400, "InvalidArgument", "bad continuation token") from None
        prefix = q.get("prefix", "")
        encode = q.get("encoding-type") == "url"
        n = self.world.count(bucket, self.clock())
        rows, i = [], start
        while i < n and len(rows) < max_keys:
            key = self.world.key(bucket, i)
            if key.startswith(prefix):
                size = self.world.size(bucket, i)
                shown = urllib.parse.quote_plus(key, safe="/") if encode else xml_escape(key)
                rows.append("<Contents><Key>%s</Key><LastModified>%s</LastModified><ETag>&quot;%s&quot;</ETag>"
                            "<Size>%d</Size><StorageClass>STANDARD</StorageClass></Contents>"
                            % (shown, _iso(ANCHOR + i * 60).replace("Z", ".000Z"), "%032x" % (i * 7919), size))
            i += 1
        while i < n and not self.world.key(bucket, i).startswith(prefix):
            i += 1
        more = i < n
        token = base64.urlsafe_b64encode(str(i).encode()).decode().rstrip("=") if more else ""
        body = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                '<Name>%s</Name><Prefix>%s</Prefix><KeyCount>%d</KeyCount><MaxKeys>%d</MaxKeys>%s'
                '<IsTruncated>%s</IsTruncated>%s%s%s</ListBucketResult>'
                % (bucket, xml_escape(prefix), len(rows), max_keys,
                   "<EncodingType>url</EncodingType>" if encode else "", "true" if more else "false",
                   "<ContinuationToken>%s</ContinuationToken>" % q["continuation-token"]
                   if q.get("continuation-token") else "",
                   "<NextContinuationToken>%s</NextContinuationToken>" % token if more else "", "".join(rows)))
        return _Reply(body.encode("utf-8"))


def seed_aoss_history(store, now, max_pages=20, step=1800, days=7):
    """Give an empty demo database a week of AOSS totals, as the scanner would have saved."""
    if store.aoss_samples_since(now - days * DAY):
        return 0
    world = DemoAoss()
    count = 0
    for i in range(int(days * DAY // step), 0, -1):
        t = now - i * step
        for bucket in AOSS_BUCKETS:
            n = world.count(bucket, t)
            listed = min(n, max_pages * 1000)
            store.add_aoss_sample(t, bucket, world.totals(bucket, listed), listed, listed < n)
            count += 1
    return count


# ------------------------------------------------------------- rendering

def render_box(headers, rows, widths):
    """Render a bordered table with hard-wrapped cells like the sco CLI."""
    border = "+" + "+".join("-" * (w + 2) for w in widths) + "+"

    def lines_of(text, w):
        out = []
        for part in str(text).split("\n"):
            out.extend([part[i:i + w] for i in range(0, len(part), w)] or [""])
        return out

    def emit(cells, center):
        cols = [lines_of(c, w) for c, w in zip(cells, widths)]
        height = max(len(c) for c in cols)
        out = []
        for i in range(height):
            parts = []
            for col, w in zip(cols, widths):
                s = col[i] if i < len(col) else ""
                parts.append(" " + (s.center(w) if center else s.ljust(w)) + " ")
            out.append("|" + "|".join(parts) + "|")
        return out

    out = [border] + emit(headers, True) + [border]
    for row in rows:
        out += emit(row, False)
    out.append(border)
    return "\n".join(out) + "\n"


def render_columns(headers, rows):
    """Render a whitespace-aligned table (two leading spaces, two between columns)."""
    widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]
    lines = ["  " + "".join(h.ljust(w) + "  " for h, w in zip(headers, widths))]
    for r in rows:
        lines.append("  " + "".join(v.ljust(w) + "  " for v, w in zip(r, widths)))
    return "\n".join(lines) + "\n"


def _error(message, code=70):
    line = json.dumps({"level": "error", "message": message,
                       "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return code, "", line + "\n"


def _not_found(what, name):
    return _error("Error: failed to get %s: 404 Not Found\nBackend error response: "
                  "{\"code\":5, \"message\":\"NotFound\", \"details\":[]} (%s)" % (what, name))


def _parse_args(tokens):
    opts, pos = {}, []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.startswith("-"):
            key = t.lstrip("-")
            if "=" in key:
                key, val = key.split("=", 1)
            elif i + 1 < len(tokens) and not tokens[i + 1].startswith("-"):
                val = tokens[i + 1]
                i += 1
            else:
                val = ""
            opts[key] = val
        else:
            pos.append(t)
        i += 1
    return opts, pos


class FakeSco(Sco):
    """``Sco`` whose process execution is replaced by the demo world."""

    is_demo = True

    def __init__(self, latency=0.0, clock=time.time, exec_latency=0.0, **kw):
        Sco.__init__(self, **kw)
        self.world = DemoWorld()
        self.latency = latency
        self.exec_latency = exec_latency
        self.clock = clock
        self.calls = []

    def _exec(self, args, timeout):
        self.calls.append(list(args))
        if self.latency:
            time.sleep(self.latency)
        now = self.clock()
        cmd = tuple(args[:3])
        if args[:1] == ["version"]:
            # Like the real tool: banner on stderr, component table on stdout.
            return 0, "\nRegistry releases:\nVERSION   MARKERS\n", "Version: 2.0.5-demo\nRuntime: demo\n"
        if cmd == ("acp", "jobs", "list"):
            return self._list(_parse_args(args[3:])[0], now)
        if cmd == ("acp", "jobs", "describe"):
            return self._describe(_parse_args(args[3:])[1], now)
        if cmd == ("acp", "jobs", "get-workers"):
            return self._workers(_parse_args(args[3:])[1], now)
        if cmd == ("cci", "apps", "list"):
            return self._cci(now)
        if cmd == ("afs", "dir-quota", "list"):
            return self._afs(_parse_args(args[3:])[0], now)
        return _error("unknown command \"%s\" for \"sco\"" % " ".join(args[:3]), 1)

    def _exec_tty(self, args, script, timeout):
        """The demo answer to the GPU query (gpu_query has already checked the arguments)."""
        self.calls.append(list(args))
        if self.exec_latency:
            time.sleep(self.exec_latency)
        now = self.clock()
        if script != GPU_QUERY_SCRIPT:
            return _error("unexpected input")[2]
        opts, pos = _parse_args(args[3:])
        name, worker = (pos[0] if pos else ""), opts.get("worker-name", "")
        job = self.world.find(name, now)
        st = job.state_at(now) if job else None
        if st is None or st[0] != "RUNNING" or worker not in [self.world.worker_name(job, i)
                                                             for i in range(job.replicas)]:
            return _not_found("worker", worker)[2]
        if _rng("smi-timeout", job.uid, worker, int(now // SLOT)).random() < 0.02:
            raise ScoError("timeout", "exec 超过 %d 秒没有完成" % timeout)
        return self.world.smi_output(job, worker, now)

    def _list(self, opts, now):
        try:
            size = int(opts.get("page-size", "10"))
            page = int(opts.get("page-token", "1"))
        except ValueError:
            return _error("Error: invalid page parameters")
        if not 1 <= size <= 500 or page < 1:
            return _error("Error: page size must be between 1 and 500")
        states = set(re.findall(r'state\s*=\s*"([A-Z_]+)"', opts.get("filter", "")))
        after = parse_time(opts.get("created-after"))
        before = parse_time(opts.get("created-before"))
        prefix = opts.get("user-name", "")
        visible = []
        for job in self.world.jobs(now):
            st = job.state_at(now)
            if st is None:
                continue
            if states and st[0] not in states:
                continue
            if after is not None and job.created < after:
                continue
            if before is not None and job.created > before:
                continue
            if prefix and not job.user.startswith(prefix):
                continue
            visible.append((job, st))
        visible.sort(key=lambda js: (-js[0].created, js[0].name))
        chunk = visible[(page - 1) * size: page * size]
        if not chunk:
            return 0, "No jobs found\n", ""
        body = json.dumps([self.world.raw_job(j, st) for j, st in chunk], indent=2)
        if len(body) > MAX_MESSAGE:
            return _error("Error: failed to list jobs: 429 Too Many Requests\nBackend error response: "
                          "{\"code\":8, \"message\":\"grpc: received message larger than max (%d vs. %d)\", "
                          "\"details\":[]}" % (len(body), MAX_MESSAGE))
        return 0, body + "\n", ""

    def _describe(self, pos, now):
        name = pos[0] if pos else ""
        job = self.world.find(name, now)
        st = job.state_at(now) if job else None
        if st is None:
            return _not_found("job", name)
        return 0, json.dumps(self.world.raw_job(job, st, describe=True), indent=2) + "\n", ""

    def _workers(self, pos, now):
        name = pos[0] if pos else ""
        job = self.world.find(name, now)
        st = job.state_at(now) if job else None
        if st is None:
            return _not_found("job", name)
        rows = []
        if st[0] in ("RUNNING", "STARTING"):
            spec_id, desc, gpus, cpu, mem, mig = job.spec
            resource = "%s(加速芯片:%d,\nvCPU:%d核,\n内存:%dGiB)" % (spec_id.split(".")[0], gpus or mig, cpu, mem)
            rng = _rng("workers", job.name)
            for i in range(job.replicas):
                running = st[0] == "RUNNING"
                rows.append([self.world.worker_name(job, i), resource,
                             "10.0.%d.%d" % (rng.randint(0, 255), rng.randint(1, 254)) if running else "",
                             "10.1.%d.%d" % (rng.randint(0, 255), rng.randint(1, 254)) if running else "",
                             "Running" if running else "Pending"])
        width = max([len(r[0]) for r in rows] + [12])
        return 0, render_box(["WORKER_NAME", "RESOURCE", "HOST_IP", "POD_IP", "PHASE"], rows,
                             [width, 16, 14, 14, 7]), ""

    def _cci(self, now):
        rows = []
        for a in self.world.cci_apps(now):
            desc, gpus, cpu, mem = a["spec"]
            ready = 1 if a["state"] == "RUNNING" else 0
            created = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(a["created"] + TABLE_TZ[0]))
            created += ".%06d %s" % (int((a["created"] % 1) * 1e6), TABLE_TZ[1])
            rows.append(["%s\n(%s)" % (a["display"], a["name"]),
                         "%s\n(%s)" % (a["cluster"][1], a["cluster"][0]),
                         "%d/1" % ready,
                         "%s(GPU:%d, vCPU:%d, Memory:%dGiB)" % (desc, gpus, cpu, mem),
                         ZONE, a["user"], created, a["state"], "NORMAL"])
        headers = ["Display Name\n(Name)", "Cluster Display Name\n(Cluster Name)",
                   "Instance Count\n(Ready/Total)", "Instance Spec", "Zone", "Creator",
                   "Create Time", "State", "Priority"]
        return 0, render_box(headers, rows, [28, 26, 14, 16, 9, 10, 12, 11, 8]), ""

    def _afs(self, opts, now):
        vol = opts.get("i") or opts.get("volumeID", "")
        path = opts.get("d") or opts.get("dirPath", "")
        if vol != DEMO_VOLUME:
            return _not_found("volume", vol)
        used, quota, files = self.world.afs_usage(now)
        tb = 1024.0 ** 4
        headers = ["ID", "DIR PATH", "FILE QUANTITY QUOTA", "USED FILE QUANTITY", "CAPACITY QUOTA",
                   "USED CAPACITY", "RUNNING STATE"]
        row = [DEMO_VOLUME, path or "/", "0", str(files), "%.1f TB" % (quota / tb),
               "%.1f TB" % (used / tb), "setting"]
        return 0, render_columns(headers, [row]), ""

