"""What needs attention now: short findings made from the same data as the pages.

:func:`build` runs one function for each kind of finding. A rule without its data says nothing, and
what another finding already says is left out. A finding is a dict:

``id``
    the same as long as it is about the same thing, so that the page can keep its place;
``kind``, ``level``
    the rule, and critical, warning, good or info;
``title``, ``body``, ``metric``
    at most TITLE_WIDTH Chinese characters, a sentence or two with the numbers, and the figure that
    counts;
``since``
    since when it is so, in epoch seconds: where it is about several things, for the one that has lasted longest.
    None when that is not known, and for what has no beginning;
``runs``
    the runs it is about, the longest first, MOST_RUNS at most: ``{"key", "name", "project", "state", "t"}``. ``t`` is
    since when a card does not compute (state idle or stall) or is hot (running), when a request was made (queued), or
    when a run was taken back (taken). Empty for what is not about runs;
``page``, ``args``
    where to see more: ``spot`` with a ``cluster``, ``wall`` with a ``card`` (its key in the matrix), what to ``show``
    (temp) or a ``project``, ``timeline`` with a ``project`` and the time ``from`` and ``to``, ``jobs`` with a
    ``state`` (queued, or taken with ``left``: only what is not there again, and with ``only`` just the names in
    ``pick``), ``usage``, ``storage``, ``settings``.
    With ``job``, the key of a run, on any page: that run's details.
"""

import math
import time
from collections import Counter, namedtuple

from . import analytics
from .analytics import MIN_WAITS, RECLAIMING_S, SURVIVE_S, USUAL_WAITS, hours_text, num_text, span_text
from .gpu import LOW_UTIL_PCT, SETTLE_S
from .metrics import DAY, HOUR, SOURCE_NAMES, cluster_kind, joined, pct_text
from .model import ACTIVE_PHASES, holds_gpus
from .projects import OTHER, Grouper, own_name
from .sco import source_fault

MOST = 8
MOST_RUNS = 3
MOST_NAMES, BETWEEN = 12, "~"   # so many names an address of the page 任务 takes, and what stands between them there
TITLE_WIDTH = 18
LABEL_WIDTH = 16          # a display name inside a sentence

SPOT_HOURS = 72           # the window of the numbers about the clusters, as on their page
CARD_HOURS = 6            # the window of the cards, as the pages ask for it when they show what the cards do now
MANY_GPUS = 5             # losing as many at once is critical
WAVE_OVER_S = 3600        # "it is over" is news for this long
RESUMED_GPUS = 3
LEFT_RAN_S = 3600         # a name that has run for longer than this is work that somebody wants to go on,
LEFT_AFTER_S = 900        # and a scheduler puts a name back sooner than this
LEFT_HOURS = 6
STANDARD_IDLE_S = 600
OVERDUE_S = 1800          # nobody minds a request that is twenty minutes old
LOW_CARDS, LOW_PROJECT_PCT = 4, 30.0
DELTA_PCT, DELTA_HOURS = 15.0, 24.0
AFS_PCT, AFS_CRITICAL_PCT = 85.0, 95.0
AFS_DAYS, AFS_CRITICAL_DAYS = 14.0, 3.0
HOT_C, HOT_S = 85, 1800   # a card at the limit is above it at one reading and below at the next
AS_LONG = .9              # a card works as long on another cluster when it has this share of the hours there
SOURCE_FAILS = 3

# Which kinds a level can hold, the most important first.
ORDER = {"critical": ("stale", "left", "afs", "wave"),
         "warning": ("quick_fail", "left", "idle_cards", "standard_idle", "wave", "hard", "overdue", "low_project",
                     "hot", "afs", "stale"),
         "good": ("easy", "wave_over"),
         "info": ("usage_delta",)}
LEVELS = tuple(ORDER)


# --------------------------------------------------------------------------- words


def _width(text):
    """The width in Chinese characters; Latin ones are half as wide, dashes and dots are not."""
    return sum(1.0 if ord(c) >= 0x2000 else .5 for c in text)


def _cut(name, width):
    """A name that is no wider than ``width``. The middle goes: names differ at their ends."""
    if _width(name) <= width:
        return name
    head, tail = name[:-4], name[-4:]
    while head and _width(head + "…" + tail) > width:
        head = head[:-1]
    return head + "…" + tail


def _titled(name, rest):
    """A title that begins with a name, which is cut when it leaves no room for the rest."""
    return joined(_cut(name, TITLE_WIDTH - _width(" " + rest)), rest)


def _found(kind, level, title, body, metric, page, about="", since=None, runs=(), **args):
    return {"id": "%s:%s" % (kind, about) if about else kind, "kind": kind, "level": level, "title": title,
            "body": body, "metric": metric, "since": None if since is None else int(since), "runs": list(runs),
            "page": page, "args": args}


def _listed(counts, names):
    """"Agent RL 3 张、评测 1 张" of ``{project: GPUs}``, the largest first, three at most."""
    some = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    text = "、".join("%s %d 张" % (names(pid), n) for pid, n in some[:3])
    return text + ("等" if len(some) > 3 else "")


# ---------------------------------------------------------------- what the rules look at


class _View:
    """The parts, and what several rules need from them, worked out once."""

    def __init__(self, parts, now):
        self.parts, self.now, self.me = parts, now, parts.get("me") or ""
        self.sources = parts.get("sources") or {}
        self.runs = parts.get("runs") or []
        self.mine = [r for r in self.runs if self.me and r.user == self.me]
        self.active = [r for r in self.mine if r.phase in ACTIVE_PHASES]
        self.queued = [r for r in self.mine if r.phase == "queued" and r.gpus and r.created is not None]
        self.spot_queue = [r for r in self.queued if r.quota == "SPOT"]
        self.grouper = parts.get("grouper") or Grouper(())
        self.spot = parts.get("spot") or analytics.spot_answer(self.runs, self.grouper, now, SPOT_HOURS, self.me)
        self.computing = {c["name"]: c for c in self.spot["clusters"] if c["kind"] == "computing"}
        self.crashes = analytics.crashes(self.runs, now, self.me, self.project)
        self.waves = _last_waves(self)
        self.cards = _cards_now(self)
        # What a job that has just started does says nothing yet: it is loading.
        self.settled = [c for c in self.cards if now - c.run.started >= SETTLE_S]

    def project(self, run):
        return self.grouper.of(run.display_name, run.name)

    def project_name(self, pid):
        return self.grouper.name_of(pid)

    def cluster_name(self, name):
        """What a cluster is called at the beginning of a title."""
        return next((c["display_name"] for c in self.spot["clusters"] if c["name"] == name), name) if name else "有个集群"

    def minutes(self, seconds):
        """A length of time that is at least a minute."""
        return span_text(max(1.0, seconds / 60.0))

    def told(self, some):
        """``[(run, state, t), ...]``, the longest first, as the ``runs`` of a finding."""
        return [{"key": run.key, "name": run.display_name or run.name, "project": self.project(run), "state": state,
                 "t": int(t)} for run, state, t in some[:MOST_RUNS]]


def _last_waves(v):
    """The newest reclaim wave of each cluster, if it ended in the last hour."""
    out = {}
    for w in analytics.waves(v.runs, v.now, v.now - WAVE_OVER_S, me=v.me, project=v.project):
        out[w["cluster"]] = w
    return [w for w in out.values() if w["t_end"] > v.now - WAVE_OVER_S]


class _Card:
    """A card of a running job of mine: its last sample, the highest temperature of the last HOT_S seconds, the last
    one and since when it is hot, and what analytics.standing says about it."""

    def __init__(self, run, some, now, fresh, older):
        _, node, self.gpu, _, self.util, self.mem, _, _ = some[-1]
        temps = [s[6] for s in some if s[6] is not None and now - s[0] <= HOT_S]
        self.temp, self.last_temp = max(temps, default=None), temps[-1] if temps else None
        self.hot_since = _hot_since(some, now)
        self.key, self.run = analytics.card_key(node, self.gpu), run
        self.state, self.low_since, self.longer = analytics.standing(some, run.started, now, fresh, older)


def _hot_since(some, now):
    """The first of the last readings at the limit that are no more than HOT_S apart, None when there is none now."""
    since = None
    for s in reversed(some):
        if (now if since is None else since) - s[0] > HOT_S:
            break
        if s[6] is not None and s[6] >= HOT_C:
            since = s[0]
    return since


def _cards_now(v):
    """The cards of my running jobs that have a fresh sample."""
    running = {r.key: r for r in v.mine if holds_gpus(r.phase, r.started) and r.started is not None}
    cards = analytics.by_card(v.parts.get("samples") or ())
    fresh = analytics.fresh_for(cards, v.parts.get("period") or 0)
    return [_Card(running[key], some, v.now, fresh, v.parts.get("older")) for _, _, key, some in cards
            if key in running and v.now - some[-1][0] < fresh]


# --------------------------------------------------------------------------- the rules


def _stale(v):
    for name, s in v.sources.items():
        if not s.get("enabled", True) or (s.get("fails") or 0) < SOURCE_FAILS:
            continue
        error, seen = str(s.get("error") or "").strip().rstrip("。.").strip(), s.get("updated_at")
        body = "连续 %d 轮没取到。" % s["fails"]
        if error or s.get("error_kind"):
            body += source_fault(name, s.get("error_kind"), error) + "。"
        if seen is not None:
            body += "页面上是 %s前的数据。" % v.minutes(v.now - seen)
        yield _found("stale", "critical" if name == "jobs_active" else "warning",
                     joined("取不到", SOURCE_NAMES.get(name, name)), body, "%d 轮" % s["fails"], "settings", name, since=seen)


def _full_day(v, afs):
    """``(title, metric)`` of a usage that will reach the quota. After that day jobs fail, so of the days between
    which it lies the first one is told as well."""
    def day(t):
        return "今天" if t < analytics.day_start(v.now, 1) else time.strftime("%m-%d", time.localtime(t))
    likely, first = v.now + afs["days_to_full"] * DAY, afs.get("full_from")
    text = day(likely)
    metric = text if text == "今天" else "约 " + text
    title = joined("AFS", metric, "写满")
    if first is not None and first < likely and day(first) != text:
        title += joined("，最早", day(first))
    return title, metric


def _afs(v):
    afs = v.parts.get("afs") or {}
    pct, days, growth = afs.get("used_pct"), afs.get("days_to_full"), afs.get("growth_bytes_per_day")
    soon = days is not None and days <= AFS_DAYS
    if pct is None or (pct < AFS_PCT and not soon):
        return
    critical, used = pct >= AFS_CRITICAL_PCT or (days is not None and days <= AFS_CRITICAL_DAYS), pct_text(pct)
    body = "已用 %s，%s / %s" % (used, afs.get("used_text") or "—", afs.get("quota_text") or "—")
    if growth:
        size = _size_text(abs(growth))
        body += "，最近每天%s%s" % ("增加" if growth > 0 else "减少", size if size.startswith("不到") else "约 " + size)
    body += "。"
    if pct >= 100:
        title, metric = "AFS 写满了", used
    elif soon:
        title, metric = _full_day(v, afs)
        if "最早" in title and afs.get("step_bytes"):
            body += "平台按 %s TB 一档报用量，所以写满的日子有几天出入。" % num_text(afs["step_bytes"] / 1024.0 ** 4, 2)
    else:
        title, metric = "AFS 已用 " + used, used
    yield _found("afs", "critical" if critical else "warning", title, body, metric, "storage")


def _size_text(size):
    """Bytes with two digits that count: the platform gives the usage in steps of 0.1 TB."""
    gib = size / 1024.0 ** 3
    if gib < 1:
        return "不到 1 GB"
    if gib >= 1000:
        return "%s TB" % num_text(gib / 1024, 1)
    step = 10.0 ** max(0, int(math.log10(gib)) - 1)
    return "%s GB" % num_text(round(gib / step) * step)


def _taken(wave):
    """"11 张，其中我的 9 张"."""
    all_, mine = wave["gpus"], wave["mine_gpus"]
    return "%d 张，%s" % (all_, "没有我的" if not mine else "全是我的" if mine == all_ else "其中我的 %d 张" % mine)


def _wave(v):
    """Told for as long as the cluster counts as reclaiming on the pages. Where to go instead is for them to say: it
    depends on how long a job runs, and whether it can go on where it was."""
    for w in v.waves:
        ago = v.now - w["t_end"]
        if ago >= RECLAIMING_S:
            continue
        # As long as the pages call the cluster so, and by the same words.
        body = "近 %s收回 %s" % (v.minutes(v.now - w["t"]), _taken(w))
        most = max(sorted(w["projects"]), key=w["projects"].get) if w["projects"] else OTHER
        if most != OTHER:  # what belongs to no project says nothing here
            body += joined("，都是" if len(w["projects"]) == 1 else "，主要是", v.project_name(most), "的")
        yield _found("wave", "critical" if w["mine_gpus"] >= MANY_GPUS else "warning",
                     _titled(v.cluster_name(w["cluster"]), "正在回收"), body + "。", "−%d" % w["gpus"], "spot",
                     "%s:%d" % (w["cluster"], w["t"]), since=w["t"], cluster=w["cluster"])


def _wave_over(v):
    for w in v.waves:
        ago = v.now - w["t_end"]
        if ago < RECLAIMING_S or not (w["mine_gpus"] or v.spot_queue):
            continue
        back = sum(r.gpus for r in v.runs if r.cluster == w["cluster"] and r.quota == "SPOT" and r.phase == "running"
                   and r.started is not None and r.started > w["t_end"])
        if back < RESUMED_GPUS:
            continue
        body = "上一次回收潮 %s前结束，收回 %s。之后开跑的有 %d 张还在跑。" % (v.minutes(ago), _taken(w), back)
        yield _found("wave_over", "good", _titled(v.cluster_name(w["cluster"]), "恢复开跑"), body, "+%d" % back, "spot",
                     "%s:%d" % (w["cluster"], w["t"]), since=w["t_end"], cluster=w["cluster"])


Left = namedtuple("Left", "run ran back")


def _ran(ended):
    """For how many seconds a name had run when it was taken back last. ``ended``: its runs, the newest first; those
    count that were taken back one after the other."""
    ran, after = 0.0, None
    for r in ended:
        if not analytics.reclaimed(r) or (after is not None and after - r.ended > LEFT_HOURS * HOUR):
            break
        ran, after = ran + r.ended - r.started, r.created or 0.0
    return ran


def _losses(runs, known, since):
    """The losses from ``since`` on after which nobody asked for that name for LEFT_AFTER_S: ``Left(run, ran, back)``,
    with how long the name had run, and when it was asked for again, None while it is not. ``runs``: all of one name,
    ``known``: up to when nothing of it is missing.

    A scheduler waits longer and longer after runs that die at once, so the run must have survived."""
    ended = sorted((r for r in runs if r.ended is not None), key=lambda r: r.ended, reverse=True)
    active = [r for r in runs if r.ended is None]
    for i, run in enumerate(ended):
        if run.ended < since:
            break
        if not analytics.reclaimed(run) or run.ended - run.started < SURVIVE_S:
            continue
        back, ran = min((r.created or 0.0 for r in active + ended[:i]), default=None), _ran(ended[i:])
        if (known if back is None else back) - run.ended >= LEFT_AFTER_S and ran > LEFT_RAN_S:
            yield Left(run, ran, back)


def _left(v):
    """Work of mine that was taken back, and that nobody has asked for again.

    What has happened since the list of jobs was read last is not known, and as long as the history is still being
    read a name may well have come back."""
    if ((v.sources.get("jobs_recent") or {}).get("backfill") or {}).get("done") is False:
        return
    seen, by = (v.sources.get("jobs_active") or {}).get("updated_at"), {}
    for r in v.mine:
        by.setdefault(own_name(r.display_name, r.name), []).append(r)
    by.pop(None, None)  # what goes by a name of the platform never comes back under that one
    known = v.now if seen is None else min(v.now, seen)
    some = [x for runs in by.values() for x in _losses(runs, known, v.now - LEFT_HOURS * HOUR)]
    left = sorted((x for x in some if x.back is None), key=lambda x: (-x.ran, x.run.key))
    if not left:
        return
    title, body, args = "%d 个被收回的任务没有再排队" % len(left), "", {"state": "taken", "left": 1}
    if len(left) == 1:
        run, ran, _ = left[0]
        title, args = _titled(run.display_name, "没有再排队"), {"job": run.key}
        once = ran <= run.ended - run.started
        body = "%s前被收回，%s了 %s。" % (v.minutes(v.now - run.ended), "跑" if once else "前后跑", v.minutes(ran))
    else:
        body = "，".join(joined(_cut(x.run.display_name, LABEL_WIDTH), "跑了 " + v.minutes(x.ran)) for x in left[:2])
        body += "，还有 %d 个。" % (len(left) - 2) if len(left) > 2 else "。"
        names = [x.run.display_name or x.run.name for x in left]
        if len(names) <= MOST_NAMES and not any(BETWEEN in n for n in names):
            args.update(only=1, pick=BETWEEN.join(names))
    # By the newest loss, whether that name is back by now or not: it is another one when a name joins, and stays the
    # same when one leaves.
    yield _found("left", "warning" if v.active else "critical", title, body, "%d 个" % len(left), "jobs",
                 int(max(x.run.ended for x in some)), since=min(x.run.ended for x in left),
                 runs=v.told([(x.run, "taken", x.run.ended) for x in left]), **args)


def _quick_fail(v):
    for pid, (dead, tried, usual) in v.crashes.items():
        name = v.project_name(pid)
        body = "近 1 小时开跑 %d 个，%d 个在 5 分钟内失败" % (len(tried), len(dead))
        if usual is not None:
            body += "，别的任务平时%s会这样" % ("几乎不" if usual < .005 else "有 %d%% " % round(100 * usual))
        hour = {"from": int(v.now - HOUR), "to": int(v.now)}
        yield _found("quick_fail", "warning", _titled(name, "一开跑就失败"), body + "。先看日志。",
                     "%d 个" % len(dead), "timeline", pid, since=min(r.ended for r in dead), project=pid, **hour)


def _idle_cards(v):
    """One notice for all of them: it names the number that the pages show."""
    cards = [c for c in v.cards if c.state in ("idle", "stall")]
    if not cards:
        return
    cards.sort(key=lambda c: (c.low_since, not c.longer, c.key))
    held, one, longest = [c.mem for c in cards if c.state == "stall"], len(cards) == 1, cards[0]
    first = {}
    for c in cards:
        first.setdefault(c.run.key, (c.run, c.state, c.low_since))
    title = "%d 张卡空着" if not held else "%d 张卡占着显存没在算" if len(held) == len(cards) else "%d 张卡没在算"
    body = "%s，%s%s %s，" % (_listed(Counter(v.project(c.run) for c in cards), v.project_name), "" if one else "最久的",
                            "至少" if longest.longer else "已经", v.minutes(v.now - longest.low_since))
    if held and len(held) < len(cards):
        body = "%d 张空着，%d 张占着显存。%s" % (len(cards) - len(held), len(held), body)
    elif held:
        body += "显存%s占 %d%%，" % ("" if one else "平均", round(sum(held) / len(held)))
    yield _found("idle_cards", "warning", title % len(cards), body + "利用率低于 %d%%。" % LOW_UTIL_PCT,
                 "%d 张" % len(cards), "wall", since=longest.low_since, runs=v.told(list(first.values())),
                 card=longest.key)


def _standard_idle(v):
    """The standard quota counts on the computing clusters only: debug jobs do not use it. An instance
    (CCI) can; the platform does not say whether it does, so one that might keeps this quiet."""
    quota = (v.parts.get("mine") or {}).get("reserved_quota_gpus") or 0
    quota -= sum((a.get("gpus") or 0) * (a.get("ready") or 0) for a in v.parts.get("cci_apps") or ()
                 if a.get("mine") and cluster_kind(a.get("cluster")) == "computing")
    standard = [r for r in v.mine if r.quota == "RESERVED" and cluster_kind(r.cluster) == "computing" and r.gpus]
    active = [r for r in standard if r.phase in ACTIVE_PHASES]
    free = quota - sum(r.gpus for r in active)
    if free <= 0 or not v.active or any(r.phase == "queued" for r in active):
        return
    ends = [r.ended for r in standard if None not in (r.started, r.ended)] if not active else []
    if ends and v.now - max(ends) < STANDARD_IDLE_S:
        return
    idle = v.minutes(v.now - max(ends)) if ends else None
    fit = sum(1 for r in v.spot_queue if r.gpus <= free)
    body = "已经空了 %s。" % idle if idle else "" if active else "最近没有用过。"
    body += "排队的请求里有 %d 个放得下，可以拿一个改用标准资源。" % fit if fit else "它不会被收回，适合放长任务。"
    yield _found("standard_idle", "warning", "标准卡空着" if quota == 1 else "%d 张标准卡空着" % free, body,
                 idle or "%d 张" % free, "jobs", since=max(ends, default=None), state="queued")


def _wait_now(c):
    """What a request for one card waits on a cluster now, in minutes, the figure that the pages show. None when it is
    longer than any wait seen."""
    return c["wait_now"]["p50"]


def _works_less(c, other):
    """A request on ``c`` can be expected to work clearly less in its first day than one on ``other``, by what
    /api/spot recommends a cluster by. The shorter wait is not everything: some give a card quickly and take it
    back soon."""
    return (c["first_day_h"] or 0) < AS_LONG * (other["first_day_h"] or 0)


def _less_work(c, other, name, begin="现在提交"):
    """"现在提交，24 小时里大约能跑 12 小时，gpu_cluster_a 能跑 19 小时"; ``name``: what ``other`` is called. "" when it
    is not so, or not known."""
    if not c["first_day_h"] or not _works_less(c, other):
        return ""
    return "%s，24 小时里大约能跑 %s，%s" % (
        begin, span_text(c["first_day_h"] * 60), joined(name, "能跑 " + span_text(other["first_day_h"] * 60)))


def _hard_places(v):
    """``[(cluster, quicker one)]`` where my requests wait on a cluster that hardly starts any."""
    out = []
    for name, c in v.computing.items():
        if c["mood"] != "hard" or not any(r.cluster == name for r in v.spot_queue):
            continue
        here = _wait_now(c)
        quicker = [o for o in v.computing.values() if o["mood"] in ("easy", "normal") and _wait_now(o) is not None
                   and (here is None or _wait_now(o) < here)]
        if quicker:
            out.append((c, min(quicker, key=_wait_now)))
    return out


def _hard(v):
    """The figure is what a request has to wait now, or how long the oldest one has waited where that cannot be
    told. Then the body has it after "等了", by which the pages know the two apart."""
    for c, other in _hard_places(v):
        lately, usual = c["wait_now"], span_text(c["wait_now"]["usual_p50"])
        waiting = [r for r in v.runs if r.cluster == c["name"] and r.quota == "SPOT" and r.phase == "queued"
                   and r.created is not None]
        metric = v.minutes(v.now - min(r.created for r in waiting))
        if lately["n"] < MIN_WAITS:
            why = "近 3 小时几乎没有要 1 张的请求开跑，最久的请求已经等了 %s" % metric
        elif lately["p50"] is None:  # longer than any wait so far
            why = "近 3 小时开跑 %d 张，还有 %d 张在排队，最久的已经等了 %s，平时一般等 %s" % (
                c["last_3h"]["starts"], sum(r.gpus for r in waiting), metric, usual)
        else:
            metric = span_text(lately["p50"])
            why = "现在要等 %s，一般等 %s" % (metric, usual)
        less = _less_work(other, c, "这里", "交到那里")
        body = "我有 %d 张在这里排队。%s。%s%s。" % (
            sum(r.gpus for r in v.spot_queue if r.cluster == c["name"]), why,
            joined(other["display_name"], "现在要等 " + span_text(_wait_now(other))), less and "，不过" + less)
        yield _found("hard", "warning", _titled(c["display_name"], "现在难抢"), body, metric, "spot", c["name"],
                     cluster=c["name"])


def _overdue(v):
    """My requests that are late: they have waited longer than the time within which eight in ten for just as many cards
    were started on that cluster, and for half an hour at least. It is the rule of isLate in js/core/queue.js, with the
    figures that /api/forecast has as ``usual``, so what the bell counts are the requests that the pages mark. For a
    size that is seldom asked for these go back further than the runs here do, so whoever has that answer gives them.

    Nothing of this goes to the desktop. A message is only sent for a request that has waited for as long as the person
    has set (notify.queue_long_minutes, see Collector._detect_events)."""
    of, usual, late = v.parts.get("usual"), analytics.usual_waits(v.runs, v.now), []
    for r in v.spot_queue:
        if v.now - r.created <= OVERDUE_S:
            continue
        u = of(r.key) if of else usual(r.cluster, r.quota, r.gpus)
        if u and u["n"] >= USUAL_WAITS and u["p80"] is not None and v.now - r.created > u["p80"] * 60:
            late.append((r, u))
    if not late:
        return
    late.sort(key=lambda x: (x[0].created, x[0].key))
    (r, u), one = late[0], len(late) == 1
    waited, half, most = v.minutes(v.now - r.created), span_text(max(1.0, u["p50"])), span_text(max(1.0, u["p80"]))
    body = "%s，那里要 %d 张的请求，%s八成等 %s以内。" % (
        joined("" if one else "最久的", _cut(r.display_name or r.name, LABEL_WIDTH), "在", v.cluster_name(r.cluster),
               "等了 " + waited), r.gpus, "" if half == most else "一半等 %s以内，" % half, most)
    yield _found("overdue", "warning", "有个请求等得太久" if one else "%d 个请求等得太久" % len(late), body, waited,
                 "jobs", since=r.created, runs=v.told([(r, "queued", r.created) for r, _ in late]), state="queued",
                 **({"job": r.key} if one else {}))


def _low_project(v):
    """A project whose cards compute, but little. That some do nothing is what _idle_cards says."""
    by = {}
    for c in v.settled:
        if None not in (c.util, c.mem):
            by.setdefault(v.project(c.run), []).append(c)
    for pid, cards in sorted(by.items()):
        busy = [c.util for c in cards if c.low_since is None]
        if len(cards) < LOW_CARDS or not busy or sum(busy) / len(busy) >= LOW_PROJECT_PCT:
            continue
        util, mem = (sum(getattr(c, k) for c in cards) / len(cards) for k in ("util", "mem"))
        body = "%d 张卡平均利用率只有 %d%%，显存平均占 %d%%。" % (len(cards), round(util), round(mem))
        yield _found("low_project", "warning", _titled(v.project_name(pid), "平均利用率偏低"), body, "%d%%" % round(util),
                     "wall", pid, project=pid)


def _hot(v):
    """Whether a card slows down at such a temperature the platform does not say, so neither does this."""
    hot = sorted((c for c in v.cards if c.temp is not None and c.temp >= HOT_C), key=lambda c: (-c.temp, c.key))
    if not hot:
        return
    top, since = hot[0], {}
    for c in hot:
        since[c.run] = min(c.hot_since, since.get(c.run, c.hot_since))
    name = _cut(top.run.display_name or top.run.name, LABEL_WIDTH)
    if top.run.gpus > 1:
        name = joined(name, "的第 %d 张卡" % (top.gpu + 1))
    name, still = joined("" if len(hot) == 1 else "最热的是", name), all(c.last_temp >= HOT_C for c in hot)
    title = "%d 张卡 %d °C 以上" if still else "%d 张卡近半小时到过 %d °C"
    body = "%s，近半小时最高 %d °C%s。" % (
        name, round(top.temp), "" if top.last_temp >= HOT_C else "，现在 %d °C" % round(top.last_temp))
    runs = sorted(((run, "running", t) for run, t in since.items()), key=lambda x: (x[2], x[0].key))
    yield _found("hot", "warning", title % (len(hot), HOT_C), body, "%d °C" % round(top.temp), "wall", since=runs[0][2],
                 runs=v.told(runs), show="temp", card=top.key)


def _easy(v):
    """A cluster that starts requests quickly, for itself and next to the others."""
    waits = {name: _wait_now(c) for name, c in v.computing.items()}
    asked = {r.cluster for r in v.spot_queue if r.cluster in v.computing}
    named = {other["name"] for _, other in _hard_places(v)}
    best = v.computing.get((v.spot.get("submit") or {}).get("cluster"))
    for name, c in v.computing.items():
        if c["mood"] != "easy" or asked == {name} or name in named:
            continue
        if any(w is not None and w < waits[name] and v.computing[other]["mood"] != "reclaiming"
               for other, w in waits.items() if other != name):
            continue
        body = "所有人近 3 小时开跑 %d 张，现在要等 %s" % (c["last_3h"]["starts"], span_text(waits[name]))
        usual = c["wait_now"]["usual_p50"]
        if usual is not None and usual >= 1.3 * waits[name]:
            body += "，一般等 %s" % span_text(usual)
        # Those are named that would gain by standing here instead.
        elsewhere = sum(r.gpus for r in v.spot_queue if r.cluster in asked - {name}
                        and not _works_less(c, v.computing[r.cluster]))
        body += "。我有 %d 张在别处排队。" % elsewhere if elsewhere else "。"
        less = _less_work(c, best, best["display_name"]) if best else ""
        body += less and less + "。"
        yield _found("easy", "good", _titled(c["display_name"], "现在好抢"), body, span_text(waits[name]), "spot", name,
                     cluster=name)


def _usage_delta(v):
    covered = v.parts.get("coverage_from")
    if covered is None or covered > v.now - 2 * DAY:
        return
    now = analytics.gpu_hours(v.mine, v.now - DAY, v.now, v.project)
    before = analytics.gpu_hours(v.mine, v.now - 2 * DAY, v.now - DAY, v.project)
    total, earlier = sum(now.values()), sum(before.values())
    pct = analytics.change_pct(total, earlier)
    if pct is None or abs(pct) < DELTA_PCT or max(total, earlier) < DELTA_HOURS:
        return
    more, word, sign = (1, "多", "+") if pct > 0 else (-1, "少", "−")
    if pct < 200:
        figure = "%d%%" % round(abs(pct))
        title, metric = "卡时比前一天%s %s" % (word, figure), sign + figure
    else:
        figure = num_text(total / earlier, 1)
        title, metric = "卡时是前一天的 %s 倍" % figure, "×" + figure
    body = "近 24 小时 %s 卡时，再往前 24 小时 %s。" % (hours_text(total), hours_text(earlier))
    change = {pid: more * (now.get(pid, 0) - before.get(pid, 0)) for pid in set(now) | set(before)}
    if len(change) > 1:
        most = max(sorted(change), key=change.get)
        body += "%s，%s了 %s。" % (joined("主要是", v.project_name(most)), word, hours_text(change[most]))
    yield _found("usage_delta", "info", title, body, metric, "usage")


RULES = (_stale, _afs, _left, _wave, _quick_fail, _idle_cards, _standard_idle, _hard, _overdue, _low_project, _hot,
         _easy, _wave_over, _usage_delta)


def runs_since(now):
    """From when on build() needs everybody's runs."""
    return min(analytics.waves_since(now - WAVE_OVER_S), analytics.forecast_since(now))


def build(parts, now):
    """What needs attention, the most important first, MOST at most.

    ``parts`` holds what is known; a key that is missing or None keeps the rules quiet that need it:

    ``me``, ``grouper``
        my account and the projects.Grouper;
    ``runs``
        everybody's, from Answers.runs_since(runs_since(now));
    ``usual``
        a function: the key of a request of mine -> the ``usual`` of it in /api/forecast;
    ``samples``, ``period``, ``older``
        of store.gpu_samples_since(analytics.matrix_since(now, CARD_HOURS)), gpu.interval_seconds, and an
        analytics.LookBack for the cards that did not compute in any of the samples;
    ``mine``, ``cci_apps``, ``afs``, ``sources``
        the parts of the snapshot: summary.mine, cci_apps, afs, sources;
    ``coverage_from``
        since when all jobs are known;
    ``spot``
        the answer of /api/spot over SPOT_HOURS, when there is one at hand."""
    view = _View(parts, now)
    found = [x for rule in RULES for x in rule(view)]
    found.sort(key=lambda x: (LEVELS.index(x["level"]), ORDER[x["level"]].index(x["kind"])))
    return found[:MOST]
