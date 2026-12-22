"""Demo mode: a synthetic workspace served in exactly the formats ``sco`` prints.

The world is a pure function of a fixed seed and the time, so it keeps moving while the panel
runs and goes on after a restart as if it had never been switched off. ``FakeSco`` only replaces
the low-level process execution; all real parsers still run. In this file, in this order:

- clusters: when spot cards are given out, and when they are taken back
- habits: who submits what, and how one request follows the other
- the jobs and what sco prints about them
- the rhythm of a job: how hard its cards work, the same in nvidia-smi and in the history
- logs, the shared pool, the object storage
- the past weeks that an empty demo database starts with
"""

import base64
import bisect
import hashlib
import http.client
import io
import json
import math
import random
import re
import threading
import time
import urllib.error
import urllib.parse
from xml.sax.saxutils import escape as xml_escape

from . import analytics
from . import gpu as gpu_mod
from . import sco as sco_mod
from .aoss import Credentials
from .config import DEMO_PROJECTS
from .model import is_active, job_key, mark_deleted, normalize_job, parse_time, refresh
from .notify import about_run, about_wait
from .pool import READING
from .projects import Grouper
from .sco import (ACTIVE_STATES, GPU_QUERY_SCRIPT, MARK_APPS, MARK_BEGIN, MARK_END, MARK_GPU, MARK_NO_SMI,
                  Sco, ScoError, marked_section, parse_size)

DEMO_WORKSPACE = "demo-ws"
DEMO_VOLUME = "11111111-2222-4333-8444-555555555555"
DEMO_ME = "L900000001"
ZONE = "cn-demo-1"
# sco prints table times in the local zone of the machine it runs on, with the offset;
# the demo prints them as a machine on China Standard Time would.
TABLE_TZ = (8 * 3600, "+0800 CST")
TENANT = "00000000-0000-4000-8000-000000000000"
SEED = 20261207
ANCHOR = 1764547200.0  # fixed origin of everything that repeats
SLOT = 300.0
HOUR = 3600.0
DAY = 86400.0
BLOCK = 6 * HOUR  # what happens at random moments is drawn for this much time at once
HISTORY_DAYS = 14  # what an empty demo database is filled with
LOOKBACK = (HISTORY_DAYS + 1) * DAY
MAX_MESSAGE = 4194304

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

GPU_NAME = "NVIDIA H100 80GB HBM3"
GPU_MEM_MIB = 81559
MIG_MEM_MIB = 40192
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


# --------------------------------------------------------------- time and chance

def _rng(*parts):
    key = ("%d|" % SEED + "|".join(str(p) for p in parts)).encode()
    return random.Random(int.from_bytes(hashlib.sha256(key).digest()[:8], "big"))


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(t)))


def _hex(rng, n):
    return "%0*x" % (n, rng.getrandbits(4 * n))


def _token(bits, n):
    """``n`` lower-case letters and digits out of the integer ``bits``, as in generated job names."""
    out = []
    for _ in range(n):
        bits, k = divmod(bits, 36)
        out.append("0123456789abcdefghijklmnopqrstuvwxyz"[k])
    return "".join(out)


def _pick(rng, options):
    return options[int(rng.random() * len(options))]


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


def _hash(*numbers):
    """A repeatable number in [0, 1) out of whole numbers, much cheaper than a generator."""
    h = 0x9E3779B97F4A7C15
    for n in numbers:
        h = ((h ^ n) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        h ^= h >> 32
    # Without this last step, numbers that follow each other give a pattern one can see.
    h = (h * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return (h ^ h >> 29) / 18446744073709551616.0


def _smooth(x):
    """0 below 0, 1 above 1, and a soft step in between."""
    return 0.0 if x <= 0 else 1.0 if x >= 1 else x * x * (3 - 2 * x)


def _noise(seed, x):
    """A smooth random curve between -1 and 1 that turns about once per unit of ``x``."""
    i = math.floor(x)
    a, b = _hash(seed, i), _hash(seed, i + 1)
    return 2 * (a + (b - a) * _smooth(x - i)) - 1


def _swing(t, days, phase):
    return math.sin(2 * math.pi * (t - ANCHOR) / (days * DAY) + phase)


def campus_day(t):
    """Number of the day at the campus (UTC+8) that ``t`` falls on."""
    return int((t + 8 * HOUR) // DAY)


def day_start(day):
    return day * DAY - 8 * HOUR


# How many people want cards, hour by hour at the campus (0 to 1).
BUSY = (0.46, 0.34, 0.24, 0.16, 0.12, 0.10, 0.13, 0.22, 0.42, 0.72, 0.93, 1.00,
        0.84, 0.80, 0.93, 1.00, 0.98, 0.90, 0.72, 0.70, 0.78, 0.82, 0.74, 0.60)


def busy(t):
    """How many people want cards at ``t``, 0 to 1: the rhythm of the day, and a quieter weekend."""
    h = ((t + 8 * HOUR) % DAY) / HOUR
    i = int(h)
    level = BUSY[i] + (BUSY[(i + 1) % 24] - BUSY[i]) * (h - i)
    return level * (0.66 if (campus_day(t) + 3) % 7 >= 5 else 1.0)  # day 0 was a Thursday


# --------------------------------------------------------------------- clusters

class Wave:
    """One reclaim wave: the platform takes ``share`` of the running spot cards back."""

    __slots__ = ("start", "length", "share", "reopen")

    def __init__(self, start, length, share, hold):
        self.start, self.length, self.share = start, length, share
        self.reopen = start + length + hold  # no card is given out before


class Cluster:
    """When one cluster gives spot cards out and when it takes them back.

    Cards come free a few at a time, and a request waits until a number of them went to others.
    So waits follow the time of day, requests start in clumps, and hardly any starts right after
    a wave, while the cards are still wanted elsewhere.
    """

    # What the caches below may hold; everything in them can be worked out again.
    KEEP = 400

    def __init__(self, name, display, rate=0.0, need=0.0, waves=0.0, share=(0.0, 0.0), hold=0.0, early=0.0,
                 hazard=0.0, tide=0.0):
        self.name, self.display = name, display
        self.debug = "debug" in name
        self.rate = rate      # times per hour that cards come free, at average load
        self.need = need      # cards given to others before a 1-GPU request gets one (median)
        self.per_day = waves  # reclaim waves on a working day, about
        self.share = share    # the smallest and the largest share of the cards that a wave takes
        self.hold = hold      # minutes without new cards after a large wave, about
        self.early = early    # chance that a new card is taken back again within the first minutes
        self.hazard = hazard  # cards taken back one by one, per card and hour, after that
        self.tide = tide      # phase of the slow ups and downs
        self._waves = {}
        self._given = {}

    def load(self, t):
        """How contended the cluster is: 1 on average, 0.4 before dawn, up to 2 on a bad day."""
        drift = 1 + 0.22 * _swing(t, 4.7, self.tide) + 0.12 * _swing(t, 11.3, 2 * self.tide)
        return (0.32 + 1.12 * busy(t)) * drift

    def waves(self, day):
        """The reclaim waves that start on one campus day, in order."""
        out = self._waves.get(day)
        if out is None:
            rng, times, out, last = _rng("waves", self.name, day), [], [], 0.0
            for _ in range(_poisson(rng, self.per_day * 1.9)):
                t = day_start(day) + rng.uniform(0, DAY)
                if rng.random() < 0.10 + 0.90 * busy(t):  # cards are wanted back when people work
                    times.append(t)
            for t in sorted(times):
                if t - last > 50 * 60:
                    size, (low, high) = rng.random() ** 2, self.share
                    out.append(Wave(t, rng.uniform(90, 300) + 500 * size, low + (high - low) * size,
                                    60 * self.hold * (0.25 + size) * rng.uniform(0.7, 1.4)))
                    last = t
            if len(self._waves) > self.KEEP:
                self._waves.clear()
            self._waves[day] = out
        return out

    def waves_from(self, t):
        """The reclaim waves after ``t``, one after the other without an end."""
        day = campus_day(t)
        while True:
            for w in self.waves(day):
                if w.start > t:
                    yield w
            day += 1

    def _cards_given(self, block):
        """When spot cards were given out in one block of time, one entry per card."""
        out = self._given.get(block)
        if out is None:
            rng, t, end = _rng("given", self.name, block), block * BLOCK, (block + 1) * BLOCK
            closed = [w for d in range(campus_day(t - BLOCK), campus_day(end) + 1) for w in self.waves(d)
                      if w.start < end and w.reopen + HOUR > t]
            out, top = [], 3.0 * self.rate
            while True:
                t += rng.expovariate(top / HOUR)
                if t >= end:
                    break
                rate = self.rate / self.load(t)
                for w in closed:
                    if w.start <= t < w.reopen:
                        rate = 0.0
                    elif w.reopen <= t < w.reopen + HOUR:
                        rate *= 0.25 + 0.75 * (t - w.reopen) / HOUR
                if rng.random() * top < rate:
                    out.extend(t + 4 * i for i in range(1 + int(rng.expovariate(0.8))))
            out.sort()
            if len(self._given) > self.KEEP:
                self._given.clear()
            self._given[block] = out
        return out

    def start_after(self, rng, t, gpus):
        """When a spot request of ``t`` starts."""
        if not self.rate:
            return t + rng.uniform(25, 240)
        need = int(self.need * rng.lognormvariate(0, 0.85) * (1 + 0.5 * math.log(gpus, 2)))
        block = int((t + 20) // BLOCK)
        given = self._cards_given(block)
        i = bisect.bisect(given, t + 20) + need
        while i >= len(given):
            i -= len(given)
            block += 1
            given = self._cards_given(block)
        return given[i] + rng.uniform(0, 25)

    def taken_back(self, rng, start, until, gpus):
        """When the platform takes the cards of a spot run back; None when it may run to ``until``."""
        if self.debug:
            return None
        end = until
        if gpus < 8:  # whole nodes go in waves only
            spared = 1.0 if gpus == 1 else 3.0
            early = self.early * (0.45 + 0.6 * self.load(start)) / spared
            x = rng.random()
            if x < early / 2:
                end = start + rng.uniform(15, 285)
            elif x < early:
                end = start + 300 + 2400 * rng.random() ** 2
            else:
                end = start + rng.expovariate(self.hazard / HOUR / spared)
        for w in self.waves_from(start):
            if w.start >= min(end, until):
                break
            if rng.random() < w.share:
                end = w.start + w.length * rng.random() ** 1.5
                break
        return end if end < until else None


# One spot cluster that is slow to give a card but leaves it for many hours, one that is fast and
# takes cards back in waves, and the two small ones for debugging, where nothing is taken back.
SLOW, FAST, DEBUG, MIG = CLUSTERS = (
    Cluster("gpu-cluster-a", "gpu_cluster_a", rate=5.0, need=8.0, waves=0.75, share=(0.05, 0.30), hold=70,
            early=0.02, hazard=0.004, tide=0.9),
    Cluster("gpu-cluster-b", "gpu_cluster_b", rate=20.0, need=5.0, waves=4.6, share=(0.10, 0.55), hold=45,
            early=0.12, hazard=0.014, tide=2.6),
    Cluster("debug-cluster-a", "debug_cluster_a"),
    Cluster("debug-mig-cluster-a", "debug_mig_cluster_a"),
)


# ----------------------------------------------------------------------- habits

class Habit:
    """One sort of job of one person: ``lanes`` requests at a time, each followed by the next.

    A lane asks for cards, waits, runs until it is done or loses the cards, and asks again. It
    starts afresh every ``days`` days, so any moment can be worked out from the lane's last
    start, without going through everything since the beginning of the world.
    """

    fast = 0.5           # share of the lanes that ask in the fast cluster
    spread = 0.6         # of the running time (sigma of its logarithm)
    gpus, workers = 1, 1
    quota = "SPOT"
    rest = (20, 150)     # seconds from the end of a run to the next request
    days = 3.0
    awake = None         # hours of the campus day in which requests are made; (19, 28) is 19:00 to 4:00
    wax = None           # (share, days, phase): how the number of lanes comes and goes over weeks
    burst = None         # (a day, fewest, most, runs of each): requests that come many at a time instead
    story = None         # (hours, function): one job in every so many hours instead, see _forgotten and those after it
    resumes = False      # a run that lost its cards goes on where it was, under the same name
    debug = False        # runs in the debug clusters
    done, stopped = 0.94, 0.04  # how runs end that keep their cards; the rest fails
    refused = 0.0        # share of the requests that fail before they run: an image or a directory that is not there
    trouble = False      # hit by the hours in which the code is broken (see _broken)

    def __init__(self, key, user, lanes, names, slow_h, fast_h, **kw):
        self.key, self.user, self.lanes, self.names = key, user, lanes, names
        self.hours = (slow_h, fast_h)  # typical running time in the slow and in the fast cluster
        for name, value in kw.items():
            setattr(self, name, value)

    def lanes_at(self, t):
        if not self.wax:
            return self.lanes
        share, days, phase = self.wax
        return self.lanes * (1 - share + share * _swing(t, days, phase))


# What the panel has something special to say about must be there whenever somebody looks. So it does not hang on
# chance: every few hours one job of mine goes a certain way. These functions set the times of ``job``, the one that
# belongs to the hours from ``begin`` on.

def _forgotten(rng, job, begin):
    """Its card is taken back, in a wave if one comes, and nobody asks for another one. Every 4.5 hours: then the
    last of them was always hit within six hours, and not only just now."""
    job.end, wave = begin + rng.uniform(0, HOUR), next(job.cluster.waves_from(begin))
    if wave.start < begin + HOUR:
        job.end = wave.start + wave.length * rng.random() ** 1.5
    job.end_state, job.start = "FAILED", job.end - rng.uniform(1.3, 8.0) * HOUR
    job.created = job.start - rng.uniform(200, 4000)


def _stuck(rng, job, begin):
    """Its program stops working after a few hours, and nobody sees it before the next day. Every 12 hours: then
    one of them has always done nothing for more than six."""
    job.start = begin + rng.uniform(0, 1800)
    job.created = job.start - rng.uniform(600, 5000)
    job.stuck = job.start + rng.uniform(2.5, 4.0) * HOUR
    job.end, job.end_state = job.start + rng.uniform(23.5, 25.0) * HOUR, "SUSPENDED"


def _passed_over(rng, job, begin):
    """For hours the cards go to others that asked later. Every 3 hours: then one of them has always waited for more
    than two. In less than that, just after a wave, perhaps nobody has got a card yet."""
    job.created = begin + rng.uniform(0, 900)
    job.start = job.created + rng.uniform(5.5, 5.9) * HOUR
    job.end, job.end_state = job.start + rng.uniform(0.8, 2.2) * HOUR, "SUCCEEDED"


def _refused(rng, job, begin):
    """It fails before it runs, as one does whose image is not there. Every day, late in the morning."""
    job.created = begin + rng.uniform(2, 4) * HOUR
    job.start = job.end = job.cancel_at = job.created + rng.uniform(20, 90)
    job.end_state = "FAILED"


def _deleted(rng, job, begin):
    """Somebody deletes it while it runs, and sco does not know it any more. Every day, in the afternoon."""
    job.start = begin + rng.uniform(1, 2) * HOUR
    job.created = job.start - rng.uniform(600, 4000)
    job.end = job.deleted_at = job.start + rng.uniform(3, 5) * HOUR
    job.end_state = "DELETED"


def member(n):
    return "L9%08d" % n


DATA_SETS = ("gsm8k", "math500", "mmlu", "bbh", "longbench", "humaneval", "ruler", "arena")
# {a|b} in a name stands for one of these, {lane} for the number of the lane, {turn} for a number that is
# another one for the next few jobs, {hex} for four hex digits and {step} for the step of a checkpoint. The
# first word also says what sort of job it is (see KINDS), and which project mine belong to.
HABITS = (
    # My four projects. Agent RL and the reward models have schedulers, which keep nodes with
    # fixed names going, and jobs submitted by hand; evaluations come in bursts.
    Habit("agent-node", DEMO_ME, 25, "agent-node-s{lane}", 10.0, 5.0, fast=0.55, spread=0.7, wax=(0.12, 41, 0.4)),
    Habit("agent", DEMO_ME, 16, "agent-{webshop|alfworld|gaia|tau|swe|browse}-{grpo|ppo|dapo|rloo}-s{1|2|3|4}",
          9.0, 6.0, fast=0.6, resumes=True, wax=(0.18, 41, 1.0), trouble=True, refused=0.02),
    Habit("rm-node", DEMO_ME, 15, "rm-node-s{lane}", 7.0, 4.0, fast=0.5, spread=0.5, wax=(0.12, 29, 2.0)),
    Habit("rm", DEMO_ME, 9, "rm-{pairwise|bt|process|critic|listwise}-{7b|13b}-s{1|2|3|4}", 5.0, 4.0, spread=0.5,
          resumes=True, wax=(0.20, 29, 3.0), refused=0.02),
    Habit("longctx", DEMO_ME, 18, "longctx-{64k|128k|256k}-{yarn|ntk|longrope|sparse|ring}-s{1|2|3|4}", 16.0, 12.0,
          fast=0.22, spread=0.5, days=5.0, resumes=True, wax=(0.16, 53, 0.0), refused=0.02),
    Habit("eval", DEMO_ME, 4, "eval-{%s}-ck{step}" % "|".join(DATA_SETS), 0.8, 0.7, fast=0.9, spread=0.5, days=1.5),
    Habit("eval-burst", DEMO_ME, 0, "eval-{%s}-ck{step}" % "|".join(DATA_SETS), 0.7, 0.6, fast=0.95, spread=0.5,
          burst=(4.2, 4, 11, 4), refused=0.015),
    Habit("longctx-big", DEMO_ME, 1, "longctx-14b-{128k|256k}-s{1|2|3}", 14.0, 8.0, fast=0.1, spread=0.4, gpus=8,
          days=5.0, resumes=True, rest=(600, 9000)),
    Habit("agent-big", DEMO_ME, 1, "agent-32b-{grpo|dapo}-s{1|2|3}", 9.0, 6.0, fast=0.4, spread=0.4, gpus=4, days=4.0,
          resumes=True, rest=(300, 5000)),
    Habit("rm-big", DEMO_ME, 2, "rm-{bt|process}-32b-s{1|2|3}", 6.0, 4.0, fast=0.4, spread=0.4, gpus=2, resumes=True,
          rest=(300, 5000)),
    Habit("agent-pair", DEMO_ME, 1, "agent-moe-{grpo|ppo}-s{1|2}", 7.0, 5.0, fast=0.5, spread=0.4, gpus=2, workers=2,
          resumes=True, rest=(900, 14000)),
    # My standard card, which the two schedulers share, and the two debug units.
    Habit("standard", DEMO_ME, 1, "{agent|rm}-node-r1", 6.5, 6.5, fast=0.0, spread=0.4, days=4.0, quota="RESERVED",
          rest=(40, 400)),
    Habit("debug", DEMO_ME, 2, "{agent-dbg|eval-smoke|rm-dbg|longctx-dbg}-{hex}", 0.7, 0.7, days=1.5,
          quota="RESERVED", rest=(60, 1500), debug=True, done=0.76, stopped=0.08),
    # One that lost its card and was forgotten, one that hangs, one that others overtake, one that never starts, and
    # one that is deleted. Their names are not among those above.
    Habit("forgotten", DEMO_ME, 0,
          "{agent-tau-rloo|agent-swe-dapo|rm-listwise-7b|longctx-64k-sparse|longctx-128k-ring}-s{turn}", 0, 0,
          fast=0.8, story=(4.5, _forgotten)),
    Habit("stuck", DEMO_ME, 0, "{agent-browse-ppo|rm-critic-13b}-s{turn}", 0, 0, fast=0.0, story=(12.0, _stuck)),
    Habit("passed-over", DEMO_ME, 0, "rm-{bt|process}-32b-s{turn}", 0, 0, fast=1.0, gpus=2, story=(3.0, _passed_over)),
    Habit("refused", DEMO_ME, 0, "longctx-{128k|256k}-{yarn|ntk}-s{turn}", 0, 0, story=(24.0, _refused)),
    Habit("deleted", DEMO_ME, 0, "rm-{pairwise|bt}-7b-s{turn}", 0, 0, fast=0.0, story=(24.0, _deleted)),

    # Eleven others. Large runs on whole nodes that go on for days.
    Habit("pretrain", member(2), 4, "pretrain-7b-{hex}", 16.0, 8.0, fast=0.15, spread=0.5, gpus=8, days=6.0,
          rest=(300, 9000), resumes=True),
    # Sweeps of short runs, a few times a day, in the fast cluster.
    Habit("sweep", member(3), 0, "sweep-lr-{hex}", 3.0, 2.2, fast=0.9, spread=0.4, burst=(2.6, 8, 20, 3)),
    # Fine-tuning on four cards, submitted during the day.
    Habit("sft", member(4), 6, "sft-{hex}", 8.0, 6.0, gpus=4, awake=(9, 24), rest=(600, 7000)),
    Habit("dpo", member(5), 9, "dpo-{hex}", 5.0, 4.0, fast=0.7, gpus=2, rest=(200, 5000)),
    # Works in the evening and at night.
    Habit("exp", member(6), 14, "exp-{hex}", 4.0, 3.0, fast=0.8, awake=(19, 28), rest=(60, 1500)),
    # Lives on the standard card and adds a few spot ones.
    Habit("probe-std", member(7), 1, "probe-{hex}", 9.0, 9.0, fast=0.0, quota="RESERVED", rest=(100, 9000)),
    Habit("probe", member(7), 5, "probe-{hex}", 9.0, 5.0, fast=0.2, rest=(100, 5000)),
    # Only ever tries things out.
    Habit("test", member(8), 4, "test-{hex}", 0.6, 0.6, spread=0.7, days=1.5, awake=(9, 23), rest=(120, 4000),
          debug=True, done=0.6, stopped=0.2),
    Habit("rl", member(9), 6, "rl-{hex}", 6.0, 5.0, fast=0.85, gpus=4, rest=(300, 6000)),
    # Long runs on single cards, almost all in the slow cluster.
    Habit("ablation", member(10), 14, "ablation-{hex}", 13.0, 6.0, fast=0.1, spread=0.5, days=5.0, rest=(30, 900)),
    Habit("vlm", member(11), 2, "vlm-{hex}", 10.0, 6.0, fast=0.7, gpus=8, days=5.0, rest=(1000, 20000)),
    Habit("vlm-std", member(11), 1, "vlm-{hex}", 8.0, 8.0, fast=0.0, quota="RESERVED", rest=(500, 9000)),
    # Notebooks and small checks on slices of a card.
    Habit("mig", member(12), 2, "mig-{hex}", 1.2, 1.2, days=2.0, awake=(10, 22), rest=(600, 9000), debug=True),
)
USERS = [(DEMO_ME, 0.18)] + [(member(n), w) for n, w in zip(range(2, 13), (
    0.06, 0.08, 0.10, 0.06, 0.08, 0.09, 0.10, 0.05, 0.04, 0.07, 0.09))]  # who opens notebooks

BURST_TIME = 12 * HOUR  # a burst is over after this long at the latest
_CHOICE_RE = re.compile(r"\{([^{}]+)\}")


def _name(pattern, rng, lane):
    def fill(m):
        what = m.group(1)
        if what == "lane":
            return "%02d" % (lane + 1)
        if what == "turn":
            return str(5 + lane % 4)
        if what == "hex":
            return _hex(rng, 4)
        if what == "step":
            return str(400 * rng.randint(2, 60))
        return _pick(rng, what.split("|"))
    return _CHOICE_RE.sub(fill, pattern)


def _broken(t):
    """Whether my code is broken at ``t``: now and then, for about an hour, runs of the agent
    project die as soon as they start."""
    rng = _rng("broken", campus_day(t))
    if rng.random() > 0.3:
        return False
    begin = day_start(campus_day(t)) + rng.uniform(10, 22) * HOUR
    return begin <= t < begin + rng.uniform(30, 70) * 60


# ------------------------------------------------------------------------- jobs

class DemoJob:
    """One run of a job, with everything that will ever happen to it."""

    # cancel_at: when it was over without having run. stuck: since when its program does nothing, where a story
    # wants it so (see Rhythm for the others).
    __slots__ = ("name", "display", "user", "cluster", "quota", "spec", "replicas", "created", "start", "end",
                 "end_state", "cancel_at", "deleted_at", "recover", "stuck", "uid", "seed", "habit", "kind", "done",
                 "_rhythm")

    def __init__(self):
        self.cancel_at = self.deleted_at = self.recover = self.stuck = self.start = self.end = self._rhythm = None
        self.habit, self.kind, self.seed, self.done = "", "other", 0, 0.0

    def state_at(self, now):
        """(state, start, complete, suspend, update, ready) at ``now``; None if not visible."""
        if now < self.created or (self.deleted_at is not None and now >= self.deleted_at):
            return None
        if self.cancel_at is not None:
            if now < self.cancel_at:
                return ("STARTING", None, None, None, self.created + 1, 0)
            if self.end_state == "FAILED":
                return ("FAILED", None, self.cancel_at, None, self.cancel_at, 0)
            return ("SUSPENDED", None, None, self.cancel_at, self.cancel_at, 0)
        if now < self.start - PULLING:
            return ("STARTING", None, None, None, self.created + 1, 0)
        if now < self.start:
            return ("STARTING", None, None, None, self.start - PULLING, self.replicas)
        if now < self.end:
            if self.recover is not None and self.recover[0] <= now < self.recover[1]:
                return (self.recover[2], self.start, None, None, self.recover[0], self.replicas - 1)
            if self.end_state == "SUSPENDED" and now >= self.end - STOPPING:
                return ("SUSPENDING", self.start, None, None, self.end - STOPPING, self.replicas)
            back = self.recover is not None and now >= self.recover[1]  # and says so, or it stays as it was
            return ("RUNNING", self.start, None, None, self.recover[1] if back else self.start, self.replicas)
        if self.end_state == "SUSPENDED":
            return ("SUSPENDED", self.start, None, self.end, self.end, 0)
        return (self.end_state, self.start, self.end, None, self.end, self.replicas)

    def queued_span(self):
        """``(from, to)`` of the time in which the job waits to run."""
        return self.created, self.start if self.cancel_at is None else self.cancel_at

    def held_span(self):
        """``(from, to)`` of the time in which it has its cards (model.holds_gpus); None if it never had any."""
        return (self.start, self.end) if self.cancel_at is None else None

    def running_spans(self):
        """The spans of time in which its state is RUNNING."""
        if self.cancel_at is not None:
            return []
        end = self.end - STOPPING if self.end_state == "SUSPENDED" else self.end
        cuts = [self.start, end] if self.recover is None else [self.start, self.recover[0], self.recover[1], end]
        return [(a, b) for a, b in zip(cuts[::2], cuts[1::2]) if a < b]

    def running_at(self, t):
        return any(a <= t < b for a, b in self.running_spans())

    def rhythm(self):
        if self._rhythm is None:
            self._rhythm = Rhythm(self)
        return self._rhythm

    @property
    def gpus(self):
        return self.spec[2] * self.replicas

    @property
    def cards(self):
        """GPUs, or slices of one, that nvidia-smi lists in one worker."""
        return self.spec[2] or self.spec[5]


PULLING = 45.0  # seconds before a run starts in which its containers are being created
STOPPING = 20.0


class DemoWorld:
    """Everybody's jobs, and what sco prints about them."""

    def __init__(self):
        self._lock = threading.RLock()
        self._made = {}  # (habit, lane, epoch) or (habit, stretch of time) -> the jobs
        self._by_name = {}
        self._offsets = {}
        self._tidied = None

    # ---------------------------------------------------------- generation

    def _offset(self, habit, lane):
        """When the epochs of a lane begin: each lane at another time."""
        key = (habit.key, lane)
        if key not in self._offsets:
            self._offsets[key] = _rng("offset", habit.key, lane).uniform(0, habit.days * DAY)
        return self._offsets[key]

    def _job(self, rng, habit, display, cluster, created, spec):
        job = DemoJob()
        bits = rng.getrandbits(128)
        job.uid, job.seed = "%032x" % bits, bits & 0xFFFFFFFF
        job.name = "pt-" + _token(bits >> 64, 8) if bits >> 122 else "run-%s-%02d" % (_token(bits, 5), bits % 100)
        job.display, job.user, job.cluster, job.quota = display, habit.user, cluster, habit.quota
        job.spec, job.replicas, job.created, job.habit = spec, habit.workers, created, habit.key
        job.kind = KIND_OF.get(display.split("-")[0], "other")
        return job

    def _run(self, rng, habit, job, seconds, limit):
        """Decide how a run ends that has ``seconds`` of work; True if the platform ended it."""
        until = min(job.start + seconds, limit)
        if habit.trouble and _broken(job.start) and rng.random() < 0.7:
            job.end, job.end_state = job.start + rng.uniform(35, 210), "FAILED"
            return False
        taken = job.cluster.taken_back(rng, job.start, until, job.gpus) if job.quota == "SPOT" else None
        if taken is not None:
            job.end, job.end_state = taken, "FAILED"
        else:
            x, stopped = rng.random(), habit.done + habit.stopped
            job.end_state = "SUCCEEDED" if x < habit.done else "SUSPENDED" if x < stopped else "FAILED"
            job.end = until if x < habit.done else job.start + (until - job.start) * rng.uniform(0.05, 1.0)
        self._break(job)
        if rng.random() < 0.04:
            job.deleted_at = job.end + 15 * 60
        return taken is not None

    def _break(self, job):
        """A node of a long run may break down; the platform then brings the job back by itself."""
        rng, life = random.Random(job.seed ^ 0xB4EA), job.end - job.start
        if life > HOUR and rng.random() < life / HOUR / (8 if job.gpus > 1 else 28):
            broke = job.start + life * rng.uniform(0.2, 0.85)
            job.recover = (broke, min(broke + rng.uniform(420, 1500), job.end - 60),
                           "RESTARTING" if rng.random() < 0.3 else "RECOVERING")

    def _where(self, rng, habit, cluster):
        """Cluster and spec of one job; in the debug clusters it is a card, a slice or no GPU at all."""
        if not habit.debug:
            return cluster, GPU_SPECS[habit.gpus]
        return _weighted(rng, (((DEBUG, DEBUG_GPU), 0.68), ((DEBUG, DEBUG_CPU), 0.14), ((MIG, MIG_SPEC), 0.18)))

    def _next_request(self, rng, habit, t):
        """``t``, or when its owner is there again."""
        if habit.awake is None:
            return t
        first, last = habit.awake
        h = ((t + 8 * HOUR) % DAY) / HOUR
        if first <= h < last or h < last - 24:
            return t
        return day_start(campus_day(t) + (h >= first)) + first * HOUR + rng.random() ** 2 * 3 * HOUR

    def _chain(self, rng, habit, lane, cluster, t, limit, runs=None):
        """One request after the other from ``t`` to ``limit`` (at most ``runs`` pieces of work)."""
        out, left, display, done, short = [], None, "", 0.0, 0
        while runs is None or runs > 0:
            t = self._next_request(rng, habit, t)
            if t >= limit - 300:
                break
            if left is None:
                typical = habit.hours[1 if cluster is FAST else 0] * HOUR
                left = min(typical * rng.lognormvariate(0, habit.spread), (4 if habit.debug else 44) * HOUR)
                display, done = _name(habit.names, rng, lane), 0.0
            where, spec = self._where(rng, habit, cluster)
            job = self._job(rng, habit, display, where, t, spec)
            job.done = done
            out.append(job)
            job.start = (where.start_after(rng, t, max(1, job.gpus)) if job.quota == "SPOT"
                         else t + rng.uniform(40, 260))
            if _hash(job.seed, 71) < habit.refused:
                job.cancel_at = job.end = t + 15 + 75 * _hash(job.seed, 72)
                job.end_state = "FAILED"
                t = job.end + 60 + 900 * _hash(job.seed, 73)  # until somebody has seen it and put it right
                continue
            given_up = min(limit, t + rng.uniform(5, 16) * HOUR)
            if job.start >= given_up:
                job.cancel_at = job.end = given_up
                job.end_state = "SUSPENDED"
                t = given_up + rng.uniform(5, 60)
                continue
            taken = self._run(rng, habit, job, left, limit)
            life = job.end - job.start
            if taken and habit.resumes:
                kept = max(0.0, life - rng.uniform(0, 600))  # up to the last checkpoint
                done, left = done + kept, max(1200.0, left - kept)
            else:
                left = None
                runs = None if runs is None else runs - 1
            # After a run that died at once, a person or a scheduler waits longer every time.
            short = short + 1 if life < 300 else 0
            t = job.end + (150 * 2 ** min(short, 4) * rng.uniform(0.6, 1.4) if short else rng.uniform(*habit.rest))
        return out

    def _lane(self, habit, lane, epoch):
        """The jobs of one lane from one of its starts to the next."""
        length = habit.days * DAY
        begin = self._offset(habit, lane) + epoch * length
        if lane >= habit.lanes_at(begin + length / 2):
            return []
        rng = _rng("lane", habit.key, lane, epoch)
        cluster = FAST if rng.random() < habit.fast else SLOW
        start, limit = begin + rng.uniform(5, 100), begin + length - rng.uniform(60, 1200)
        return self._chain(rng, habit, lane, cluster, start, limit)

    def _bursts(self, habit, block):
        """The jobs of the bursts that begin in one block of time."""
        rng, out = _rng("burst", habit.key, block), []
        per_day, fewest, most, runs = habit.burst
        for _ in range(_poisson(rng, per_day / 4 * 1.9)):
            t = block * BLOCK + rng.uniform(0, BLOCK)
            if rng.random() > 0.12 + 0.88 * busy(t):
                continue
            for i in range(rng.randint(fewest, most)):
                own = random.Random(rng.getrandbits(48))
                cluster = FAST if own.random() < habit.fast else SLOW
                out += self._chain(own, habit, i, cluster, t + 7 * i + own.uniform(0, 5), t + BURST_TIME,
                                   own.randint(1, runs))
        return out

    def _story(self, habit, k):
        """The job of the stretch of time number ``k`` of a habit that has one in each."""
        (every, tell), rng = habit.story, _rng("story", habit.key, k)
        cluster = FAST if rng.random() < habit.fast else SLOW
        job = self._job(rng, habit, _name(habit.names, rng, k), cluster, 0.0, GPU_SPECS[habit.gpus])
        tell(rng, job, k * every * HOUR)
        return [job]

    def _groups(self, habit, since, now):
        """Keys of the lanes, bursts and stories of ``habit`` that can have jobs between ``since`` and ``now``."""
        if habit.burst:
            return [(habit.key, b) for b in range(int((since - BURST_TIME) // BLOCK), int(now // BLOCK) + 1)]
        if habit.story:  # none of them is told more than a day before or two days after its stretch of time
            every = habit.story[0] * HOUR
            return [(habit.key, k) for k in range(int((since - 2 * DAY) // every), int((now + DAY) // every) + 1)]
        length, out = habit.days * DAY, []
        for lane in range(habit.lanes):
            begin = self._offset(habit, lane)
            first, last = int((since - begin) // length), int((now - begin) // length)
            out += [(habit.key, lane, k) for k in range(first, last + 1)]
        return out

    def _tidy(self, now):
        """Once a day of its time, forget what ended long ago."""
        if self._tidied is not None and abs(now - self._tidied) < DAY:
            return
        self._tidied = now
        for key in [k for k, jobs in self._made.items() if all(j.end < now - LOOKBACK - DAY for j in jobs)]:
            for job in self._made.pop(key):
                self._by_name.pop(job.name, None)

    def jobs(self, now, since=None):
        """All jobs created by ``now``, without those that were over before ``since`` (by default
        a day more than the history an empty database is filled with)."""
        since = now - LOOKBACK if since is None else since
        out = []
        with self._lock:
            self._tidy(now)
            for habit in HABITS:
                for key in self._groups(habit, since, now):
                    jobs = self._made.get(key)
                    if jobs is None:
                        make = self._bursts if habit.burst else self._story if habit.story else self._lane
                        jobs = self._made[key] = make(habit, *key[1:])
                        for job in jobs:
                            self._by_name[job.name] = job
                    out += [j for j in jobs if j.created <= now and j.end >= since]
        return out

    def find(self, name, now):
        with self._lock:
            if name not in self._by_name:
                self.jobs(now)
            return self._by_name.get(name)

    # ------------------------------------------------------------ records

    def raw_job(self, job, st, describe=False):
        state, start, complete, suspend, update, ready = st
        spec_id, desc, gpus, cpu, mem, mig = job.spec
        req = {"cpu": str(cpu), "memory": str(mem)}
        if gpus:
            req["device"] = str(gpus)
            req["nvidia.com/gpu"] = str(gpus)
        if mig:
            req["nvidia.com/mig-3g.40gb"] = str(mig)
        payload = ("python train.py --config configs/%s.yaml --run %s\n" % (job.display, job.name)) * 120
        script = "echo %s | base64 -d > /tmp/job.sh;bash /tmp/job.sh" % base64.b64encode(payload.encode()).decode()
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
            "resource_pool": {"display_name": job.cluster.display, "name": job.cluster.name,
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

    def times_out(self, job, node, now):
        """Whether nobody gets into worker ``node`` for now: one GPU query in fifty fails."""
        return _hash(job.seed, node, int(now // SLOT)) < 0.02

    def smi_output(self, job, node, now):
        """What the constant nvidia-smi query prints in worker ``node``, as a terminal shows it."""
        worker = self.worker_name(job, node)
        mig = job.spec[5]
        lines = ["Connecting to %s ..." % worker, "root@%s:/workspace# %s" % (worker, GPU_QUERY_SCRIPT),
                 MARK_BEGIN]
        if not job.cards:
            lines += [MARK_NO_SMI, MARK_END, "root@%s:/workspace# exit" % worker, "exit"]
            return "\r\n".join(lines) + "\r\n"
        rng = _rng("smi", job.uid, node, int(now))
        total = MIG_MEM_MIB if mig else GPU_MEM_MIB
        uuids = ["GPU-%s-%s-%s-%s-%s" % tuple(_hex(r, n) for n in (8, 4, 4, 4, 12))
                 for r in [_rng("uuid", job.uid, node, i) for i in range(job.cards)]]
        rows, held = [], []
        for i in range(job.cards):
            util, mem, temp, power, bandwidth = job.rhythm().read(node, i, now)
            used = int(round(total * mem / 100.0))
            held.append(used)
            jitter = 2 + 0.25 * min(util, 100 - util)
            utils = _around(rng, util, jitter, SMI_READINGS, 100)
            rows.append([(str(u), str(int(u * bandwidth)), used, int(round(temp)), "%.2f" % p)
                         for u, p in zip(utils, _around(rng, power, 0.04 * power, SMI_READINGS, 700, digits=2))])
        lines.append(MARK_GPU)
        for k in range(SMI_READINGS):
            for i in range(job.cards):
                util, memu, used, temp, power = rows[i][k]
                if mig:  # nvidia-smi knows neither for a slice of a card
                    util = memu = power = "[N/A]"
                lines.append("%d, %s, %s, %s, %s, %d, %d, %d, %s, %s" % (
                    i, GPU_NAME, uuids[i], util, memu, used, total, temp, power, "[N/A]" if mig else "700.00"))
        lines.append(MARK_APPS)
        for uuid, used in zip(uuids, held):
            left = used if used > 0.05 * total else 0  # no process on an empty card
            while left > 0:
                share = left if left < 4096 or rng.random() < 0.7 else int(left * rng.uniform(0.3, 0.6))
                lines.append("%s, %d, %d" % (uuid, rng.randint(200, 600000), share))
                left -= share
        lines += [MARK_END, "root@%s:/workspace# exit" % worker, "exit"]
        return "\r\n".join(lines) + "\r\n"

    def cci_apps(self, now):
        """About fifteen apps from the last few days, most of them switched off."""
        apps = []
        day = int((now - ANCHOR) // DAY)
        for d in range(day - 3, day + 1):
            rng = _rng("cci-day", d)
            for i in range(4):
                created = ANCHOR + d * DAY + rng.uniform(0, DAY)
                cluster = _pick(rng, (SLOW, DEBUG, DEBUG, MIG, MIG, FAST))
                if cluster is MIG:
                    spec = (MIG_SPEC[1], 1, _pick(rng, (2, 4, 8)), _pick(rng, (32, 64, 128)))
                elif cluster is DEBUG:
                    spec = _pick(rng, ((DEBUG_CPU[1], 0, 2, 8), (DEBUG_GPU[1], 1, 8, 128)))
                else:
                    spec = (GPU_SPECS[1][1], 1, _pick(rng, (8, 22)), _pick(rng, (128, 230)))
                tag = _hex(rng, 8)
                if rng.random() < 0.15:
                    display = "notebook-%s-analysis-%s" % (_pick(rng, ("long-context", "reward-model")), tag[:4])
                else:
                    display = "%s-%s" % (_pick(rng, ("app", "app", "gpu-dev")), tag[:4])
                user, shift = _weighted(rng, USERS), rng.uniform(0, 4 * HOUR)
                if created > now:
                    continue
                # An app is switched on or off a few times a day, and rather on when people work.
                on = _hash(d, i, int((now + shift) // (4 * HOUR))) < 0.10 + 0.35 * busy(now)
                state = "PROGRESSING" if now - created < 240 else "RUNNING" if on else "SUSPENDED"
                apps.append({"name": "app-" + tag, "display": display, "cluster": cluster,
                             "spec": spec, "user": user, "created": created, "state": state})
        apps.sort(key=lambda a: a["created"], reverse=True)
        return apps

    def afs_usage(self, now):
        """Slowly growing usage that drops back now and then (a cleanup)."""
        tb = 1024.0 ** 4
        frac = ((now - ANCHOR) / (30 * DAY)) % 1.0
        used = (1.25 + 0.92 * frac) * tb
        files = int(2.6e6 + 1.4e6 * frac)
        return used, 2.2 * tb, files


SMI_READINGS = 6


def _around(rng, value, spread, n, top, digits=0):
    """``n`` (an even number of) readings that scatter around ``value`` and average to it."""
    spread = max(0.0, min(spread, value, top - value))
    steps = [rng.uniform(0, spread) for _ in range(n // 2)]
    steps += [-s for s in steps]
    rng.shuffle(steps)
    out, over = [], 0.0
    for s in steps:
        want = value + s + over  # what rounding took from one reading goes to the next
        reading = round(want, digits) if digits else int(math.floor(want + 0.5))
        reading = max(0, min(top, reading))
        over = want - reading
        out.append(reading)
    return out


def _afs_text_bytes(value):
    """Round to the 0.1 TB precision the real AFS listing shows."""
    return parse_size("%.1f TB" % (value / 1024.0 ** 4))


# ----------------------------------------------------------------------- rhythm

class Kind:
    """How jobs of one sort use their cards. Pairs are the range from which each job draws its own."""

    def __init__(self, load, period, pause, every, long, high, low, mid, uneven, jitter, mem, watts):
        self.load = load      # seconds until the weights are loaded
        self.period = period  # seconds from one pause to the next
        self.pause = pause    # length of a pause: seconds, or a share of the period when below 1
        self.every = every    # each time after so many pauses comes a long one
        self.long = long      # its seconds
        self.high = high      # utilisation while the job computes, in a pause, in a long pause
        self.low = low
        self.mid = mid
        self.uneven = uneven  # how much the cards differ from each other
        self.jitter = jitter  # and one card from one minute to the next
        self.mem = mem        # memory in use, percent
        self.watts = watts    # power on top of an idle card at full use


KINDS = {
    # Rollouts take turns with updates: the model waits for its tools, then the cards are full.
    "agent": Kind((80, 240), (900, 2300), (0.36, 0.60), (5, 8), (500, 840), (78, 94), (20, 44), (26, 40),
                  9, 7, (62, 90), (400, 540)),
    # Steady, with a checkpoint now and then and an evaluation every few hours.
    "reward": Kind((90, 260), (2400, 4500), (60, 140), (3, 5), (360, 680), (89, 96), (4, 14), (46, 60),
                   2.5, 2.4, (70, 92), (490, 590)),
    # Nothing but training; the checkpoints are large.
    "longctx": Kind((150, 420), (6000, 10200), (150, 300), (3, 4), (500, 900), (96, 99), (4, 14), (66, 80),
                    0.8, 1.0, (88, 97), (530, 600)),
    # One data set after the other, with gaps while the next one is read.
    "eval": Kind((60, 200), (300, 660), (35, 110), (9, 9), (120, 200), (54, 86), (0, 6), (0, 6),
                 8, 13, (40, 78), (300, 430)),
    "other": Kind((40, 160), (240, 560), (60, 210), (9, 9), (120, 220), (28, 74), (0, 5), (0, 5),
                  12, 14, (12, 60), (240, 400)),
}
KIND_OF = {"agent": "agent", "rm": "reward", "longctx": "longctx", "eval": "eval"}  # first word of the name -> kind
EDGE = 40.0  # seconds in which the cards come up to speed after a pause, or slow down before one
WARM_UP = 600.0  # until they are as warm as they get


class Rhythm:
    """How hard one run works its cards, as a function of the time.

    Its cards share the pauses, because the workers of a training job wait for each other; they
    differ a little in level, memory and temperature. What nvidia-smi answers, the history an
    empty database is filled with and the lines of the log all follow this one clock.
    """

    def __init__(self, job):
        rng = random.Random(job.seed)
        kind = self.kind = KINDS[job.kind]
        self.seed = job.seed
        self.load = rng.uniform(*kind.load)
        self.period = rng.uniform(*kind.period)
        pause = rng.uniform(*kind.pause)
        self.pause = pause * self.period if pause < 1 else pause
        self.every, self.long = rng.randint(*kind.every), rng.uniform(*kind.long)
        self.high, self.low, self.mid = rng.uniform(*kind.high), rng.uniform(*kind.low), rng.uniform(*kind.mid)
        self.mem = rng.uniform(*kind.mem)
        self.hangs = self.gone = None
        self.begin, end = job.start or 0.0, job.end or 0.0
        if job.stuck is not None:
            self.hangs = job.stuck
        else:
            self.begin += self._trouble(rng, job.kind, self.begin, end - self.begin)
        # When the program stops working for good while the run goes on, or None.
        self.stops = self.gone if self.hangs is None else self.hangs
        # Working time counts from the end of the loading; a run that goes on where an earlier one
        # lost its cards starts in the middle.
        self.zero = self.begin + self.load - job.done
        self._cards = {}

    def _trouble(self, rng, kind, start, life):
        """Now and then cards are not used although the run goes on: its program hangs with
        everything loaded (``hangs``: since when), it is gone and the container stays (``gone``), or
        it has not begun. Returns the seconds before it begins."""
        if kind == "eval" or life < 1.5 * HOUR:
            return 0.0
        x = rng.random()
        if x < 0.030:
            self.hangs = start + life * rng.uniform(0.2, 0.75)
        elif x < 0.065:
            self.gone = start + life * rng.uniform(0.5, 0.85)
        elif x < 0.090:
            return min(rng.uniform(1200, 4200), life / 2)  # still copying its data
        return 0.0

    def cycle(self, t):
        """Number, begin and length in seconds of the working part of the cycle that ``t`` falls in.

        A cycle is a time of work and the pause after it."""
        k = int((t - self.zero) // self.period)
        return k, self.zero + k * self.period, self.period - (self.long if self.is_long(k) else self.pause)

    def is_long(self, k):
        return (k + 1) % self.every == 0

    def _floor(self, k):
        """The utilisation in the pause of cycle ``k``; no two pauses are the same."""
        low = self.mid if self.is_long(k) else self.low
        return low + (0.4 * low + 1) * (_hash(self.seed, k) - 0.5)

    def _card(self, node, gpu):
        """What sets one card apart: level, memory, drift (size, hours, phase), room temperature,
        power, memory traffic."""
        rng = random.Random(self.seed ^ (node * 64 + gpu + 1) * 0x9E3779B1)
        kind = self.kind
        warm = rng.uniform(27, 34) + (15 if _hash(self.seed, node) < 0.016 else 0)  # a few hosts are cooled badly
        return (rng.uniform(-kind.uneven, kind.uneven), max(4.0, min(98.0, self.mem + rng.uniform(-2, 2))),
                kind.jitter * rng.uniform(0.3, 0.8), rng.uniform(1.6, 6.0), rng.uniform(0, 6.3), warm,
                rng.uniform(*kind.watts), rng.uniform(0.38, 0.62), rng.getrandbits(32))

    def read(self, node, gpu, t):
        """``(utilisation %, memory %, temperature, watts, memory traffic per utilisation)`` of a card."""
        card = self._cards.get((node, gpu))
        if card is None:
            card = self._cards[node, gpu] = self._card(node, gpu)
        level, mem, drift, hours, phase, warm, watts, bandwidth, seed = card
        age, heat = t - self.begin, 0.65
        if self.stops is not None and t >= self.stops:
            util = heat = 0.0
            if self.hangs is None:
                mem = 0.0
        elif age < self.load:
            x = _smooth(1.4 * age / self.load - 0.4)
            util, mem, heat = 4 * x, mem * x, 0.2 * x
        else:
            k, begin, work = self.cycle(t)
            x, on, util = t - begin, 1.0, self.high + level
            if not EDGE <= x <= work:  # a pause, or the way into it or out of it
                on, low = _smooth(x / EDGE) * (1 - _smooth((x - work) / EDGE)), self._floor(k if x > work else k - 1)
                util = low + on * (util - low)
            util += on * drift * math.sin(t / (hours * HOUR) * 6.2832 + phase)
            util += (0.35 + 0.65 * on) * self.kind.jitter * _noise(seed, t / 400.0)
            util = max(0.0, min(100.0, util))
            if age < self.load + WARM_UP:
                util = 4 + _smooth((age - self.load) / EDGE) * (util - 4)
                heat = 0.2 + 0.45 * _smooth((age - self.load) / WARM_UP)
        mem = max(mem, 0.6 + 1.2 * bandwidth)  # what the driver takes for itself
        temp = warm + 0.43 * (heat * self.high + 0.35 * util)
        return util, mem, temp, 72 + 24 * _smooth(mem / 20.0) + util / 100.0 * watts, bandwidth


# ------------------------------------------------------------------------- logs

LOG_LINES = 1000  # what the real tool prints at once when a stream is opened
LOG_WAIT = 0.2
# For each kind of training: seconds from one line to the next, and where the loss ends and starts.
STEP_SECONDS = {"agent": (14, 24), "reward": (2.6, 4.6), "longctx": (9.0, 11.5)}
LOSS = {"agent": (0.018, 0.12), "reward": (0.24, 0.70), "longctx": (1.62, 2.55)}
YELLOW, PLAIN = "\x1b[33m", "\x1b[0m"
# Text, and the range of the number in it.
WARNINGS = {
    "agent": (("KL %.3f is above its target of 0.020, the rest of the batch is skipped", 0.021, 0.048),
              ("gradient norm %.2f clipped to 1.0", 1.3, 6.0)),
    "rollouts": (("tool call timed out after %d s, the episode counts as failed", 30, 60),
                 ("episode cut off after %d turns", 32, 33)),
    "reward": (("gradient norm %.2f clipped to 1.0", 1.3, 9.0),
               ("%d pairs skipped, both answers are the same", 2, 9),
               ("a data worker was slow, %.1f s for one batch", 2.0, 7.5)),
    "longctx": (("gradient norm %.2f clipped to 1.0", 1.2, 6.0),
                ("a document of %d tokens is longer than the context and was split", 270000, 900000),
                ("attention cache nearly full, %.1f GiB moved to the host", 0.8, 4.0)),
    "eval": (("%d answers could not be parsed, counted as wrong", 2, 12),
             ("sample %d reached the token limit", 40, 1900)),
}


def _clock(seconds):
    s = int(max(0, seconds))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%02d:%02d" % (s // 60, s % 60)


def _bar(label, done, total, spent, unit="it"):
    """A progress bar as training scripts draw it."""
    share = float(done) / total
    eighths = int(share * 80)
    blocks = "█" * (eighths // 8) + (" ▏▎▍▌▋▊▉"[eighths % 8] if eighths % 8 else "")
    left = spent / share - spent if share else 0
    return "%s: %3d%%|%s| %d/%d [%s<%s, %.2f%s/s]" % (
        label, int(100 * share), blocks.ljust(10), done, total, _clock(spent), _clock(left),
        done / spent if spent else 0, unit)


class JobLog:
    """What one run prints: pieces of text, each with the moment it is printed.

    They are worked out from the run and the time alone, so a log that is opened twice shows the
    same lines, and one that is followed goes on without a seam. While the cards compute there are
    steps, in the pauses (see Rhythm) rollouts, evaluations and checkpoints.
    """

    def __init__(self, job):
        self.job, self.rhythm = job, job.rhythm()
        self.kind = job.kind if job.kind in STEP_SECONDS else "eval"
        rng = random.Random(job.seed ^ 0x5106)
        self.dir = "/mnt/afs/runs/%s" % job.display
        self._pieces = {}  # cycle -> its pieces; the last few
        if self.kind == "eval":
            self.data = next((x for x in DATA_SETS if "-%s-" % x in job.display), None) or _pick(rng, DATA_SETS)
            self.speed, self.level = rng.uniform(1.2, 5.0), rng.uniform(0.42, 0.86)  # batches per second, accuracy
            return
        self.step_s = rng.uniform(*STEP_SECONDS[self.kind])
        self.floor, self.top = [x * rng.uniform(0.88, 1.08) for x in LOSS[self.kind]]
        self.halved = rng.uniform(300, 900)  # steps until the loss is half-way down
        self.rate = _pick(rng, (1e-5, 2e-5, 5e-6, 3e-5))
        self.speed = {"agent": 17.5, "reward": 41.0, "longctx": 96.0}[self.kind] * rng.uniform(0.85, 1.2)
        self.pace = rng.uniform(1.6, 4.0)  # batches per second in an evaluation
        # A run that ends well ends with its last step; the others would have had more to do.
        work = job.end - self.rhythm.zero
        self.total = self._steps_until(self.rhythm.zero + work * (
            1 if job.end_state == "SUCCEEDED" else rng.uniform(1.2, 2.5)))

    def _steps_before(self, k):
        """How many steps the cycles before number ``k`` have."""
        r = self.rhythm
        long = k // r.every
        return long * int((r.period - r.long) / self.step_s) + (k - long) * int((r.period - r.pause) / self.step_s)

    def _steps_until(self, t):
        k, begin, work = self.rhythm.cycle(t)
        return self._steps_before(k) + int(min(t - begin, work) / self.step_s)

    def _chance(self, *numbers):
        return _hash(self.job.seed, *numbers)

    # -------------------------------------------------------- one line

    def _line(self, t, text):
        return "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t + TABLE_TZ[0])), text)

    def _warn(self, out, t, kind, *numbers):
        texts = WARNINGS[kind]
        text, low, high = texts[int(len(texts) * self._chance(41, *numbers))]
        value = low + (high - low) * self._chance(42, *numbers)
        out.append((t, self._line(t, YELLOW + "WARN " + text % value + PLAIN)))

    def _way(self, step):
        """How far the loss still has to go down: 1 at the start, 0 at the very end."""
        return 1 / (1 + (step / self.halved) ** 0.8)

    def loss(self, step):
        curve = self.floor + (self.top - self.floor) * self._way(step)
        return curve * (1 + 0.07 * (self._chance(1, step) - 0.5) + 0.02 * _noise(self.job.seed, step / 60.0))

    def lr(self, step):
        warm = min(1.0, (step + 1) / 200.0)
        return self.rate * warm * (0.54 + 0.46 * math.cos(math.pi * min(1.0, step / max(1.0, self.total))))

    def _step(self, k, i, step):
        """The line of step ``i`` of cycle ``k``."""
        loss = self.loss(step)
        rest = "lr %.2e | %.1fk tok/s" % (self.lr(step), self.speed * (0.965 + 0.07 * self._chance(2, step)))
        if self.kind == "agent":
            return "iter %d update %d | loss %.4f | kl %.4f | entropy %.3f | %s" % (
                k + 1, i + 1, loss, 0.004 + 0.013 * self._chance(3, step),
                0.55 + 0.8 * self._way(step) + 0.03 * self._chance(4, step), rest)
        more = "ppl %.2f" % math.exp(loss) if self.kind == "longctx" else "acc %.3f" % self._accuracy(loss, step)
        return "step %d/%d | loss %.4f | %s | grad %.2f | %s" % (
            step, max(step, self.total), loss, more, 0.3 + 0.8 * self._chance(3, step) ** 2, rest)

    def _accuracy(self, loss, step):
        return min(0.98, 0.5 + 0.85 * max(0.0, 0.70 - loss) + 0.03 * self._chance(5, step))

    def _success(self, step):
        return 0.74 - 0.5 * self._way(step)

    # ------------------------------------------------- a stretch of text

    def _bars(self, out, t, end, label, total, unit="it", every=1.5):
        """A progress bar from ``t`` to ``end``, drawn over itself with carriage returns."""
        n = max(2, int((end - t) / every))
        for i in range(1, n + 1):
            at = t + (end - t) * i / n
            out.append((at, "\r" + _bar(label, total * i // n, total, at - t, unit) + ("\n" if i == n else "")))

    def _upload(self, out, t, end, path):
        """Copying a file to the object storage, the way a shell shows it that prints its commands.
        That is how a secret gets into a log; this one is made up."""
        out += [(t, "+ export AWS_SECRET_ACCESS_KEY=%s\n" % AOSS_SECRET),
                (t + 0.1, "+ python tools/upload.py %s/%s s3://demo-bucket/project-a/%s/%s\n" % (
                    self.dir, path, self.job.display, path))]
        self._bars(out, t + 1, end, "upload", int(1.4 * (end - t)), "part")

    def _head(self):
        """From the start of the container to the first step."""
        job, begin, load = self.job, self.rhythm.begin, self.rhythm.load
        out = [(job.start + 1, "+ cd /workspace/%s\n" % job.display.split("-")[0]),
               (job.start + 1, "+ export HF_HOME=/mnt/afs/cache/huggingface\n"),
               (job.start + 1, "+ export AWS_SECRET_ACCESS_KEY=%s\n" % AOSS_SECRET)]
        if begin - job.start > 60:
            self._bars(out, job.start + 5, begin - 5, "copying data", 412, "file", 20)
        cards, script = max(1, job.cards), "eval.py" if self.kind == "eval" else "train.py"
        out += [(begin + 2, "+ torchrun --nproc_per_node %d %s --config configs/%s.yaml --resume auto\n" % (
                    cards, script, job.display)),
                (begin + 9, self._line(begin + 9, "world size %d, %s" % (cards * job.replicas, GPU_NAME)))]
        self._bars(out, begin + 12, begin + 0.8 * load, "loading weights", 30, "shard", 4)
        if job.done and self.kind != "eval":
            t = begin + 0.85 * load
            out.append((t, self._line(t, "resumed from %s/last (step %d)" % (
                self.dir, self._steps_until(begin + load)))))
        out.append((begin + 0.95 * load, self._line(begin + 0.95 * load, "ready after %.0f s" % (0.95 * load))))
        return out

    def _steps(self, out, k, begin, work):
        """The steps of one cycle; returns the number of the last."""
        first, n = self._steps_before(k), int(work / self.step_s)
        for i in range(n):
            step = first + i + 1
            t = begin + (i + 1 - 0.3 * self._chance(6, step)) * self.step_s
            out.append((t, self._line(t, self._step(k, i, step))))
            if self._chance(7, step) < 0.006:
                self._warn(out, t + 0.5, self.kind, step)
        return first + n

    def _rollouts(self, out, t, end, k, step):
        """The model works on tasks for the next iteration, and the cards wait for its tools."""
        n, good = max(4, int((end - t) / 6.5)), 0
        for i in range(1, n + 1):
            at = t + (end - t - 4) * (i - 0.7 * self._chance(8, k, i)) / n
            solved = self._chance(9, k, i) < self._success(step)
            good += solved
            out.append((at, self._line(at, "iter %d episode %d/%d | %d turns | reward %.1f | %.1f s" % (
                k, i, n, 2 + int(11 * self._chance(10, k, i)), solved, 4 + 26 * self._chance(11, k, i) ** 2))))
            if not solved and self._chance(12, k, i) < 0.015:
                self._warn(out, at + 0.3, "rollouts", k, i)
        out.append((end - 2, self._line(end - 2, "iter %d rollouts done | success %.1f%% | %d episodes" % (
            k, 100.0 * good / n, n))))

    def _evaluation(self, out, t, end, step):
        self._bars(out, t + 2, end - 2, "evaluating", int(self.pace * (end - t)))
        loss = 1.04 * self.floor + (self.top - self.floor) * self._way(step)
        if self.kind == "agent":
            text = "success %.1f%%" % (100 * self._success(step) + 4 * self._chance(13, step))
        elif self.kind == "longctx":
            text = "loss %.4f | ppl %.2f" % (loss, math.exp(loss))
        else:
            text = "loss %.4f | acc %.3f" % (loss, self._accuracy(loss, step))
        out.append((end - 1, self._line(end - 1, "eval at step %d | %s" % (step, text))))

    def _checkpoint(self, out, t, end, step):
        name = "step-%d" % step
        out.append((t + 1, self._line(t + 1, "saving %s/%s" % (self.dir, name))))
        self._upload(out, t + 0.35 * (end - t), end - 3, name)
        out.append((end - 2, self._line(end - 2, "%s saved, the last 2 are kept" % name)))

    def _round(self, out, k, begin, work, end):
        """One pass of an evaluation over its data set, in a few parts that differ in length."""
        n, samples = 3 + int(5 * self._chance(14, k)), 0
        cuts = [begin + work * (i + 0.6 * self._chance(15, k, i) - 0.3) / n for i in range(1, n)]
        for i, (a, b) in enumerate(zip([begin] + cuts, cuts + [begin + work])):
            batches = max(4, int((b - a) * self.speed * (0.94 + 0.12 * self._chance(16, k, i))))
            self._bars(out, a + 0.5, b - 1, "%s part %d/%d" % (self.data, i + 1, n), batches, "it", 1.0)
            samples += 8 * batches
            if self._chance(17, k, i) < 0.12:
                self._warn(out, b - 0.5, "eval", k, i)
        t = begin + work + 1
        out.append((t, self._line(t, "%s round %d | acc %.4f | %d samples | %.0f s" % (
            self.data, k + 1, self.level + 0.03 * (self._chance(18, k) - 0.5), samples, work))))
        self._upload(out, t + 2, end - 6, "round-%d.jsonl" % (k + 1))
        out.append((end - 3, self._line(end - 3, "round %d: other samples, same questions" % (k + 2))))

    def _cycle(self, k):
        """The pieces of one cycle: the work, then what happens in the pause."""
        pieces = self._pieces.get(k)
        if pieces is not None:
            return pieces
        r, out = self.rhythm, []
        _, begin, work = r.cycle(r.zero + (k + 0.5) * r.period)
        end = begin + r.period
        if self.kind == "eval":
            self._round(out, k, begin, work, end)
        else:
            step, pause = self._steps(out, k, begin, work), begin + work + 1
            if self.kind == "agent" and not r.is_long(k):
                self._evaluation(out, pause, pause + 30, step)
                self._rollouts(out, pause + 30, end - 45, k + 2, step)
                self._upload(out, end - 45, end - 2, "rollouts-%d.jsonl" % (k + 2))
            else:
                part = pause + (0.6 if r.is_long(k) else 0.3) * (end - pause)
                self._evaluation(out, pause, part, step)
                self._checkpoint(out, part, end, step)
        if len(self._pieces) > 3:
            self._pieces.clear()
        self._pieces[k] = out
        return out

    # ------------------------------------------------------ what is asked for

    def between(self, t0, t1):
        """The text printed after ``t0`` and until ``t1``."""
        r, out = self.rhythm, []
        ready, stop = r.begin + r.load, min(t1, self.job.end if r.stops is None else r.stops)
        if t0 < ready:
            out += [text for t, text in self._head() if t0 < t <= t1]
        first = max(t0, ready)
        if stop > first:
            for k in range(r.cycle(first)[0], r.cycle(stop)[0] + 1):
                out += [text for t, text in self._cycle(k) if first < t <= stop]
        if r.stops is not None and t0 < r.stops <= t1:
            out.append(self._last_words(r.stops))
        return "".join(out)

    def _last_words(self, t):
        """What is printed when the program stops working although the run goes on."""
        printed = [text for at, text in self._cycle(self.rhythm.cycle(t)[0]) if at <= t]
        text = self._line(t, YELLOW + "WARN no sign of life from the data loader, waiting" + PLAIN
                          if self.rhythm.hangs else "training ended with exit code 1, the container stays")
        return ("\n" if printed and not printed[-1].endswith("\n") else "") + text

    def tail(self, now, lines=LOG_LINES):
        """The last ``lines`` lines printed until ``now``."""
        text, t = "", now
        while t > self.job.start and text.count("\n") <= lines:
            text = self.between(t - self.rhythm.period, t) + text
            t -= self.rhythm.period
        return "\n".join(text.split("\n")[-lines - 1:])  # not splitlines: it also cuts at carriage returns


# -------------------------------------------------------------- the shared pool

# The lines of work that have a scheduler, and the habit whose jobs are its nodes. That of the evaluations has
# none, it only borrows.
POOL_LINES = {"agent": "agent-node", "eval": None, "rm": "rm-node"}
POOL_TEMPLATE = "2026-12-17a"
NEED_EVERY, NEED_LASTS = 1.5 * HOUR, 3.0 * HOUR


def _need(k):
    """``(line, share)``: again and again one line has more work than nodes. This is the ``k``-th time, and the
    share of the other nodes that work for it then."""
    return list(POOL_LINES)[int(len(POOL_LINES) * _hash(SEED, k, 1))], 0.05 + 0.33 * _hash(SEED, k, 2)


def _line_of(job):
    """The line whose scheduler keeps this job as a node, None for the others."""
    if job.habit == "standard":  # my standard card: the two take turns in submitting it
        return job.display.split("-")[0]
    return next((line for line, habit in POOL_LINES.items() if habit == job.habit), None)


def _lent(job, line):
    """``[(other line, from, to)]``: when the node ``job`` of ``line`` works for others, one after the other.

    It never works for the same one twice: a scheduler's file would tell of the second time when the first one
    began."""
    if job.habit == "standard":  # changes hands every few hours
        rng, others = random.Random(job.seed ^ 0x9001), [x for x in POOL_LINES if x != line]
        turn = rng.uniform(1.5, 3.0) * HOUR
        rng.shuffle(others)
        begins = [job.start + (2 * i + 1) * turn for i in range(len(others))]
        return [(other, t, min(t + turn, job.end)) for other, t in zip(others, begins) if t < job.end]
    out, free = [], job.start + 600
    for k in range(int((job.start - NEED_LASTS) // NEED_EVERY), int(job.end // NEED_EVERY) + 1):
        needy, share = _need(k)
        if needy == line or _hash(job.seed, k) >= share or any(needy == other for other, _, _ in out):
            continue
        begin = max(free, NEED_EVERY * (k + _hash(job.seed, k, 1)))
        end = min(job.end, NEED_EVERY * k + NEED_LASTS * (0.6 + 0.4 * _hash(job.seed, k, 2)))
        if end - begin > 900:
            out.append((needy, begin, end))
            free = end + 60
    return out


def demo_pool(world, now):
    """What pool.read_pool finds: the schedulers of three of my projects, which lend each other nodes."""
    jobs, standard = {}, None
    lines = {line: {"line": line, "at": now - (now + 47 * i) % 150, "template": POOL_TEMPLATE, "lends": 0, "borrows": 0}
             for i, line in enumerate(sorted(POOL_LINES))}
    for job in world.jobs(now, now):
        line = _line_of(job)
        if line is None or not job.running_at(now):
            continue
        lent = [x for x in _lent(job, line) if x[1] <= now]
        other, since = next(((x, a) for x, a, b in lent if now < b), (None, None))
        if lent:  # its file names only the nodes that have worked for others
            jobs[job.name] = {"owner": line, "serving": other, "since": since, "slot": job.display.rsplit("-", 1)[1]}
        if other:
            lines[line]["lends"] += 1
            lines[other]["borrows"] += 1
        if job.habit == "standard":
            back = lent[-1][2] if lent else None  # the last of the others is done, the card is its own line's again
            standard = {"job": job.name, "owner": line, "serving": other, "since": since or back}
    return {"lines": list(lines.values()), "jobs": jobs, "standard": standard}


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


def seed_aoss_history(store, now, step=1800, days=7):
    """Give an empty demo database a week of AOSS totals, as the scanner saves one after every complete pass."""
    if store.aoss_samples_since(now - days * DAY):
        return 0
    world = DemoAoss()
    count = 0
    for i in range(int(days * DAY // step), 0, -1):
        t = now - i * step
        for bucket in AOSS_BUCKETS:
            n = world.count(bucket, t)
            store.add_aoss_sample(t, bucket, world.totals(bucket, n), n, False)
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
        nodes = [self.world.worker_name(job, i) for i in range(job.replicas)] if job and job.running_at(now) else []
        if worker not in nodes:
            return _not_found("worker", worker)[2]
        if self.world.times_out(job, nodes.index(worker), now):
            raise ScoError("timeout", "exec 超过 %d 秒没有完成" % timeout)
        return self.world.smi_output(job, nodes.index(worker), now)

    def _stream(self, args, on_text, stopped):
        """The demo answer to ``acp jobs stream-logs`` (stream_logs has checked the arguments)."""
        self.calls.append(list(args))
        opened = seen = self.clock()
        job = self.world.find(args[4], opened)
        if job is None or not job.running_at(opened):
            raise ScoError("not_found", "任务不在运行，没有日志可看")
        log, text = JobLog(job), ""
        while not stopped():
            now = self.clock()
            # Like the real tool: silence for about two seconds, then the last lines all at once.
            if now >= opened + 10 * self.latency:
                text = log.between(seen, now) if text is None else log.tail(now)
                if text:
                    on_text(text.encode("utf-8"))
                text, seen = None, now
            if now >= job.end:
                return
            time.sleep(LOG_WAIT)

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
        # Only those that can match: an active job is not over yet, and none ends before it was created.
        since = now if states and states <= set(ACTIVE_STATES) else after
        visible = []
        for job in self.world.jobs(now, since):
            st = job.state_at(now)
            if (st is None or (states and st[0] not in states)
                    or (after is not None and job.created < after)
                    or (before is not None and job.created > before)
                    or (prefix and not job.user.startswith(prefix))):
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
                         "%s\n(%s)" % (a["cluster"].display, a["cluster"].name),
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


# --------------------------------------------------------------------- the past

# Raised when the jobs of the demo change: a database that was filled with other ones starts over.
WORLD = 4
# When the past was looked at: for so long before now, so many seconds apart.
TREND_STEPS = ((DAY, 300.0), (HISTORY_DAYS * DAY, 1800.0))
CARD_DAYS = 2  # every card has samples for this long; before that only the average of all has
CARD_STEPS = ((DAY, 300.0), (CARD_DAYS * DAY, 600.0), (HISTORY_DAYS * DAY, HOUR))
USAGE_DAYS = 120
ROUND_AGO = 120.0  # when the last sampling round was, so that the next is not due at once
ROUND_SECONDS = 24.0
QUEUE_LONG = 7200.0

# An average day of my projects: spot and standard GPU hours, runs, finished, failed, failed before they ran,
# reclaimed, stopped, most cards at a time, utilisation. The runs of the past weeks are known; the days before
# are drawn around this.
TYPICAL_DAY = {
    "agent": (920.0, 18.0, 165, 110, 2.1, 1.1, 46, 8.0, 47, 57.5),
    "rm": (549.0, 17.5, 138, 102, 2.1, 0.8, 28, 7.4, 30, 82.0),
    "longctx": (486.0, 6.0, 47, 32, 2.0, 1.6, 11, 2.4, 26, 91.0),
    "eval": (119.0, 6.1, 200, 161, 2.1, 1.4, 30, 8.2, 18, 57.0),
}


def _moments(since, last, steps):
    """Moments after ``since`` up to ``last``, counted back from it (see TREND_STEPS)."""
    out, t = [last] if last > since else [], last
    for span, step in steps:
        begin = max(since, last - span)
        while t - step > begin:
            t -= step
            out.append(t)
    return out[::-1]


# The runs.

def _seed_runs(store, world, me, now, since):
    """The runs since ``since`` as the panel would have them, and the marks that say so."""
    runs = _known_runs(world, me, now, since)
    store.upsert_jobs([j for _, j in runs], seen=now)
    store.kv_set("workspace", DEMO_WORKSPACE)
    store.kv_set("user_name", me)
    store.kv_set("ws:watermark", max(j["created"] for _, j in runs))
    store.kv_set("ws:synced_at", now)
    store.kv_set("ws:backfill_done", {"t": now, "pages": len(runs) // 250 + 1, "jobs": len(runs)})
    if store.kv_get("ws:coverage_from") is None:
        store.kv_set("ws:coverage_from", since)
    return runs


def _known_runs(world, me, now, since):
    """``[(job, normalized job)]``. Thousands of records differ only in their names and times, so
    the parser reads one of each sort."""
    runs, sorts = [], {}
    for job in world.jobs(now, since):
        there = job.state_at(now)
        st = there or job.state_at(job.deleted_at - 1)  # a deleted job was seen before
        state, start, complete, suspend, update, ready = st
        sort = (job.habit, job.cluster.name, job.spec, state, ready)
        if sort not in sorts:
            sorts[sort] = normalize_job(world.raw_job(job, st), me, now)
        j = dict(sorts[sort], name=job.name, uid=job.uid, display_name=job.display, created=_whole(job.created),
                 started=_whole(start), completed=_whole(complete), suspended=_whole(suspend), updated=_whole(update))
        if there is None and is_active(j):  # nobody has seen how it ended
            mark_deleted(j, _whole(job.deleted_at))
        runs.append((job, refresh(j, now)))
    return runs


def _whole(t):
    """A time as it comes back from the whole seconds that sco prints."""
    return None if t is None else float(int(t))


# The trend of all jobs.

def _trend(jobs, me, times):
    """What metrics.history_point counts at each of ``times`` (in order), without the storage.

    Working it out from the jobs of every moment would take a hundred times as long; here each
    job is added once when it changes and taken away again."""
    changes = []
    for job in jobs:
        where = (job.cluster.name, job.quota, job.user == me)
        changes += [(job.created, where, 0, 1), (job.end, where, 0, -1)]
        for slot, (a, b) in ((1, job.queued_span()), (3, job.held_span() or (0, 0))):
            if a < b:
                changes += [(a, where, slot, 1), (a, where, slot + 1, job.gpus),
                            (b, where, slot, -1), (b, where, slot + 1, -job.gpus)]
    changes.sort(key=lambda c: c[0])
    counts, i, out = {}, 0, []
    for t in times:
        while i < len(changes) and changes[i][0] <= t:
            _, where, slot, n = changes[i]
            counts.setdefault(where, [0] * 5)[slot] += n  # active, queued jobs, GPUs, running jobs, GPUs
            i += 1
        out.append(_trend_point(t, counts))
    return out


def _trend_point(t, counts):
    def four(rows):
        qj, qg, rj, rg = [sum(r[n] for r in rows) for n in (1, 2, 3, 4)]
        return {"rj": rj, "rg": rg, "qj": qj, "qg": qg}

    mine = four([r for (_, _, is_mine), r in counts.items() if is_mine])
    mine["res_g"] = sum(r[4] for (_, quota, is_mine), r in counts.items() if is_mine and quota == "RESERVED")
    clusters = {}
    for name in sorted({w[0] for w, r in counts.items() if r[0]}):
        c = clusters[name] = four([r for w, r in counts.items() if w[0] == name])
        for quota, short in (("SPOT", "spot"), ("RESERVED", "res")):
            part = four([r for w, r in counts.items() if w[:2] == (name, quota)])
            c[short + "_rg"], c[short + "_qg"] = part["rg"], part["qg"]
    return {"t": t, "ws": four(list(counts.values())), "mine": mine, "c": clusters}


def _seed_trend(store, world, me, now, since, jobs):
    """Points for the trend charts: close together for the last day, thin before."""
    times = _moments(since, now - 300, TREND_STEPS)
    for point in _trend(jobs, me, times):
        point["afs_used"] = _afs_text_bytes(world.afs_usage(point["t"])[0])
        store.add_history(point)
    return len(times)


# The GPU figures.

def _seed_cards(store, world, runs, now, since):
    """What the GPU sampler would have saved: the samples of every card for two days, the average of
    all before that, and the last round in full. Returns all readings, as store.gpu_samples_since does."""
    times = _moments(since, now - ROUND_AGO, CARD_STEPS)
    running, readings, empty = [[] for _ in times], [], {}
    for job, j in runs:
        if j["mine"] and job.cards:
            key = job_key(j)
            nodes = [gpu_mod.node_key(key, world.worker_name(job, n)) for n in range(job.replicas)]
            for a, b in job.running_spans():
                for i in range(bisect.bisect_left(times, a), bisect.bisect_left(times, b)):
                    running[i].append((job, key, nodes))
    for t, some in zip(times, running):
        rows, traffic = _round(some, t)
        if not rows:
            continue
        store.add_gpu_point(_gpu_point(t, rows, traffic, empty))
        if t >= now - CARD_DAYS * DAY:
            silent = {nodes[n] for job, _, nodes in some for n in range(job.replicas) if world.times_out(job, n, t)}
            store.add_gpu_samples(t, [r for r in rows if r[0] not in silent])
        readings += [(t,) + r for r in rows]
    if times:
        _seed_last_round(store, world, running[-1], times[-1], empty)
    return readings


def _round(running, t):
    """The cards of the ``running`` jobs at ``t``: rows for store.add_gpu_samples, and the memory
    traffic of each. For a slice of a card nvidia-smi knows neither use nor power."""
    rows, traffic = [], []
    for job, key, nodes in running:
        read, whole = job.rhythm().read, not job.spec[5]
        for n, node in enumerate(nodes):
            for i in range(job.cards):
                util, mem, temp, power, bandwidth = read(n, i, t)
                rows.append((node, i, key, util if whole else None, mem, round(temp), power if whole else None))
                traffic.append(util * bandwidth if whole else None)
    return rows, traffic


def _gpu_point(t, rows, traffic, empty):
    """gpu.trend_point of one round. ``empty`` counts for how many rounds each card has been empty."""
    for r in rows:
        if r[3] is not None and r[3] < gpu_mod.LOW_UTIL_PCT and r[4] < gpu_mod.IDLE_MEM_PCT:
            empty[r[:2]] = empty.get(r[:2], 0) + 1
        elif r[:2] in empty:
            del empty[r[:2]]

    def mean(values):
        known = [v for v in values if v is not None]
        return round(sum(known) / len(known), 1) if known else None

    return {"t": t, "util": mean([r[3] for r in rows]), "mem_pct": mean([r[4] for r in rows]),
            "mem_util": mean(traffic), "gpus": len(rows), "nodes": len({r[0] for r in rows}),
            "low": sum(1 for r in rows if r[3] is not None and r[3] < gpu_mod.LOW_UTIL_PCT),
            "idle": sum(1 for r in rows if empty.get(r[:2], 0) >= gpu_mod.IDLE_STREAK)}


def _seed_last_round(store, world, running, t, empty):
    """The latest record of each worker, as the sampler keeps it, so that the first page has figures."""
    records, failed = [], 0
    for job, key, nodes in running:
        for n, node in enumerate(nodes):
            out = world.times_out(job, n, t)
            seen = t - 300 if out else t  # a worker that did not answer keeps its last figures
            parsed = gpu_mod.parse_smi(marked_section(world.smi_output(job, n, seen)))
            for g in parsed["gpus"]:
                streak = empty.get((node, g["index"]), 0)
                g.update(low=gpu_mod.is_low(g), idle_streak=streak, maybe_idle=streak >= gpu_mod.IDLE_STREAK,
                         idle_since=t - (streak - 1) * 300 if streak else None)
            failed += out
            records.append({"key": node, "job_key": key, "job": job.name, "worker": world.worker_name(job, n),
                            "t": t, "ok": not out, "error": "exec 超过 45 秒没有完成" if out else None,
                            "error_kind": "timeout" if out else None, "ms": 45000 if out else 2100,
                            "gpus": parsed["gpus"], "procs": parsed["procs"], "samples": parsed["samples"],
                            "sampled_at": seen})
    store.add_gpu_nodes(t + ROUND_SECONDS, records)
    store.kv_set("ws:gpu_round", {
        "started_at": t, "finished_at": t + ROUND_SECONDS, "duration_s": ROUND_SECONDS, "length_s": ROUND_SECONDS,
        "manual": False, "nodes_total": len(records), "planned": len(records), "sampled": len(records) - failed,
        "failed": failed, "skipped": 0, "not_ready": 0, "worker_lists": len(running), "aborted": None,
        "errors": {"timeout": failed} if failed else {}})


# The daily usage.

def _seed_usage(store, me, now, since, readings, sampled):
    """My daily usage: counted for the days whose runs are known, typical for those before."""
    edge, days = analytics.day_start(now), 1
    while analytics.day_start(now, -days) >= since:
        days += 1
    rows = analytics.usage_days(store.runs_since(since, me), readings, now, days, Grouper(DEMO_PROJECTS))
    first = analytics.day_name(analytics.day_start(now, 1 - USAGE_DAYS))
    there = {r["day"] for r in store.usage_since(first)}
    for n in range(days, USAGE_DAYS if me == DEMO_ME else 0):
        begin = analytics.day_start(edge, -n)
        if analytics.day_name(begin) not in there:
            rows += _typical_day(begin, sampled)
    store.upsert_usage(rows)


def _typical_day(begin, sampled):
    """The daily usage of a day so long ago that its runs are forgotten."""
    day = analytics.day_name(begin)
    rng, rows = _rng("usage", day), []
    quiet = rng.uniform(0.2, 0.6) if rng.random() < 0.03 else 1.0  # the platform was being repaired
    for p in DEMO_PROJECTS:
        spot, reserved, runs, finished, failed, refused, taken, stopped, peak, util = TYPICAL_DAY[p["id"]]
        much = quiet * _demand(p["id"], begin) * rng.gauss(1.0, 0.2 if p["id"] == "eval" else 0.055)
        runs, finished, taken = [int(round(n * much * rng.gauss(1.0, 0.1))) for n in (runs, finished, taken)]
        failed, refused, stopped = [_poisson(rng, n * much) for n in (failed, refused, stopped)]
        row = _usage_row(day, p["id"], p["name"], spot * much, reserved * quiet * rng.uniform(0.8, 1.2),
                         util + rng.uniform(-2.5, 2.5) if sampled else None)
        rows.append(dict(row, runs=runs, finished=finished, failed=failed + refused, never_started=refused,
                         reclaimed=taken, stopped=stopped, peak_gpus=int(round(peak * min(1.0, much + 0.05)))))
    total = {k: sum(r[k] for r in rows) for k in analytics.USAGE_SUMS}
    total.update(day=day, project="", name="", peak_gpus=int(0.92 * sum(r["peak_gpus"] for r in rows)),
                 util_hours=sum(r["util_hours"] for r in rows) if sampled else None)
    return [{k: round(v, 2) if isinstance(v, float) else v for k, v in r.items()} for r in rows + [total]]


def _demand(project, begin):
    """How much a project does on the day that starts at ``begin``, 1 on average: its lanes come
    and go over weeks, and evaluations rest at the weekend."""
    lanes = [h for h in HABITS if h.user == DEMO_ME and h.wax and h.names.startswith(project + "-")]
    if lanes:
        return sum(h.lanes_at(begin + DAY / 2) for h in lanes) / sum(h.lanes * (1 - h.wax[0]) for h in lanes)
    return 0.75 if (campus_day(begin) + 3) % 7 >= 5 else 1.0


def _usage_row(day, project, name, spot, reserved, util):
    hours = spot + reserved
    return {"day": day, "project": project, "name": name, "gpu_hours": hours, "spot_hours": spot,
            "reserved_hours": reserved, "util_hours": None if util is None else hours * util / 100.0}


# The shared pool.

def _seed_lending(store, runs, now, since):
    """What my schedulers have lent each other since ``since``, as store.note_lending would have noted it."""
    since = max((s.last for s in store.lending_since(since)[1] if s.open), default=since)  # that far it is noted
    spans = [READING + (since, now, 1)]
    for job, j in runs:
        line = _line_of(job) if j["mine"] and job.cancel_at is None else None
        spans += [(job.name, line, other, max(a, since), min(b, now), int(b > now))
                  for other, a, b in (_lent(job, line) if line else ()) if a < now and b > since]
    store.add_lending(spans)


# What happened, in the words of the collector.

def _seed_events(store, runs, now, since):
    """The events of my runs since ``since`` as the collector would have noted them; it finds the
    same ``dedupe`` and does not note them again."""
    events = []
    for job, j in runs:
        if j["mine"]:
            events += [(e, j) for e in _job_events(job, j) if since <= e[0] <= now]
    for (t, level, kind, title, body), j in sorted(events, key=lambda e: e[0][0]):
        store.add_event(t, level, kind, title, body, j["name"], "%s:%s" % (kind, job_key(j)))


def _job_events(job, j):
    """``(t, level, kind, title, body)`` for everything that ever happens to a run (see
    Collector._on_transition)."""
    begin, out = job.start if job.cancel_at is None else job.cancel_at, []
    if begin - job.created >= QUEUE_LONG:
        out.append((job.created + QUEUE_LONG, "warn", "queue_long") + about_wait(dict(j, wait_s=QUEUE_LONG)))
    if job.cancel_at is None:
        out.append((job.start, "info", "job_running") + about_run(j, "job_running"))
    end = {"SUCCEEDED": "job_finished", "FAILED": "job_failed"}.get(job.end_state, "job_stopped")
    out.append((job.end, "error" if end == "job_failed" else "info", end) + about_run(j, end))
    return out


def seed_history(store, world, me, now, sampled=None):
    """Give the demo database the past it would have if the panel had been running all along.

    An empty one gets two weeks (and four months of daily usage), one that was left alone for a
    while gets what it missed. ``sampled`` says whether GPU figures belong to it; by default they
    do where the panel can take them. Returns the number of points added to the trend."""
    if store.kv_get("workspace", DEMO_WORKSPACE) != DEMO_WORKSPACE:
        return 0
    points = []
    if store.kv_get("demo:world") != WORLD:
        store.reset_workspace_data()  # empty, filled by an older version, or only half filled
    elif store.history_since(now - 600):
        return 0
    else:
        points = store.history_since(now - HISTORY_DAYS * DAY)
    since = points[-1]["t"] if points else now - HISTORY_DAYS * DAY
    if not points:
        store.kv_set("ws:coverage_from", None)
    midnight = analytics.day_start(since)  # whole days, for the daily usage
    sampled = sco_mod.tty_supported() if sampled is None else sampled
    runs = _seed_runs(store, world, me, now, midnight)
    readings = store.gpu_samples_since(midnight) if points else []  # what the panel saw that day itself
    if sampled:
        readings += _seed_cards(store, world, runs, now, since)
    _seed_usage(store, me, now, midnight, readings, sampled)
    _seed_lending(store, runs, now, since)
    _seed_events(store, runs, now, max(since, now - DAY))
    for t in _moments(max(since, now - 7 * DAY), now, ((7 * DAY, HOUR),)):
        used, quota, _ = world.afs_usage(t)
        store.add_afs_sample(t, _afs_text_bytes(used), _afs_text_bytes(quota))
    added = _seed_trend(store, world, me, now, since, [job for job, _ in runs])
    store.kv_set("demo:world", WORLD)
    return added
