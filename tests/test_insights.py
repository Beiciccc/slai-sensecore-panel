import json
import random
import time
import unittest

from _util import NOW

from scpanel import analytics, insights
from scpanel.projects import Grouper
from scpanel.store import Run

ME, YOU = "L900000001", "L900000002"
A, B, DEBUG = "gpu-cluster-a", "gpu-cluster-b", "debug-cluster-a"
MIN, HOUR, DAY = 60.0, 3600.0, 86400.0
RULES = [{"id": "agent", "name": "Agent RL", "prefixes": ["agent-"], "slot": 0},
         {"id": "rm", "name": "奖励模型", "prefixes": ["rm-"], "slot": 1},
         {"id": "eval", "name": "评测", "prefixes": ["eval-"], "slot": 2}]


def run(name, created=None, started=None, ended=None, phase=None, gpus=1, quota="SPOT", cluster=A, user=ME,
        label="agent-1"):
    """One run; the times are minutes from NOW. Without a phase one that started and ended was reclaimed."""
    if phase is None:
        phase = "queued" if ended is None and started is None else "running" if ended is None else "failed"

    def at(minutes):
        return None if minutes is None else NOW + minutes * MIN
    return Run(name + ":u1", name, "u1", label, user, cluster, cluster.replace("-", "_"), quota, gpus, 0, 1,
               at(created), at(started), at(ended), phase)


def started(ago, wait, n, cluster=A, user=YOU, **kw):
    """``n`` runs that started ``ago`` minutes ago after ``wait`` minutes in the queue, and are still there."""
    return [run("s-%s-%s-%s-%d" % (cluster, ago, wait, i), -ago - wait, -ago, cluster=cluster, user=user, **kw)
            for i in range(n)]


def cluster(name, usual, lately):
    """Runs of others that make a cluster what it is: how long requests wait there usually and lately."""
    return started(2000, usual, 200, name) + (started(100, lately, 60, name) if lately is not None else [])


def taken_back(ago, n, cluster=A, user=ME, **kw):
    """``n`` runs that lost their GPU ``ago`` minutes ago, a few seconds apart, after hours of work."""
    return [run("w-%s-%s-%d-%s" % (cluster, ago, i, user[-1]), -500, -400, -ago - i / 60.0, cluster=cluster,
                user=user, **kw) for i in range(n)]


def samples(r, *readings, **kw):
    """Samples of a card five minutes apart, the last a minute old: utilisation, or (utilisation, memory)."""
    gpu, temp, last = kw.get("gpu", 0), kw.get("temp", 60.0), kw.get("last", 1)
    out = []
    for i, reading in enumerate(readings):
        util, mem = reading if isinstance(reading, tuple) else (reading, 70.0)
        t = NOW - (last + 5 * (len(readings) - 1 - i)) * MIN
        out.append((t, "%s|w0" % r.key, gpu, r.key, util, mem, temp, 500.0))
    return out


def build(runs=(), now=NOW, **parts):
    g = Grouper(RULES)
    g.fit([r for r in runs if r.user == ME], now)
    return insights.build(dict({"me": ME, "grouper": g, "runs": list(runs)}, **parts), now)


def of(kind, found):
    return [x for x in found if x["kind"] == kind]


class Case(unittest.TestCase):
    def one(self, kind, runs=(), now=NOW, **parts):
        """The only finding of a kind."""
        found = of(kind, build(runs, now, **parts))
        self.assertEqual(len(found), 1, found)
        return found[0]

    def none(self, kind, runs=(), now=NOW, **parts):
        self.assertEqual(of(kind, build(runs, now, **parts)), [])


class WaveTests(Case):
    def test_mine(self):
        runs = taken_back(4, 9) + taken_back(4, 2, user=YOU)
        self.assertEqual(self.one("wave", runs), {
            "id": "wave:gpu-cluster-a:%d" % (NOW - 4 * MIN - 8), "kind": "wave", "level": "critical",
            "title": "gpu_cluster_a 正在回收", "metric": "−11", "page": "spot", "args": {"cluster": A},
            "since": NOW - 4 * MIN - 8, "runs": [], "body": "近 4 分钟收回 11 张，其中我的 9 张，都是 Agent RL 的。"})
        self.assertEqual(self.one("wave", taken_back(4, 9, label="rm-1"))["body"],
                         "近 4 分钟收回 9 张，全是我的，都是奖励模型的。")

    def test_critical_from_five_of_mine(self):
        for mine, level in ((5, "critical"), (4, "warning")):
            x = self.one("wave", taken_back(4, mine) + taken_back(4, 20, user=YOU))
            self.assertEqual((x["level"], x["metric"]), (level, "−%d" % (20 + mine)))
        self.assertEqual(self.one("wave", taken_back(4, 2, gpus=3))["level"], "critical")

    def test_others_only(self):
        x = self.one("wave", taken_back(4, 7, user=YOU))
        self.assertEqual((x["level"], x["metric"], x["body"]), ("warning", "−7", "近 4 分钟收回 7 张，没有我的。"))

    def test_the_project_that_lost_most(self):
        x = self.one("wave", taken_back(4, 3) + taken_back(5, 4, label="rm-1"))
        self.assertIn("全是我的，主要是奖励模型的。", x["body"])
        x = self.one("wave", taken_back(4, 4) + taken_back(5, 3, label="rm-1"))
        self.assertIn("全是我的，主要是 Agent RL 的。", x["body"])

    def test_what_belongs_to_no_project(self):
        """"都是其他的" would say nothing."""
        some = [r._replace(display_name=name) for r, name in zip(taken_back(4, 5), ("a", "b", "c", "d", "e"))]
        self.assertEqual(self.one("wave", some)["body"], "近 4 分钟收回 5 张，全是我的。")
        x = self.one("wave", some + taken_back(5, 4, label="rm-1"))
        self.assertTrue(x["body"].endswith("收回 9 张，全是我的。"), x["body"])

    def test_a_cluster_without_a_name(self):
        runs = taken_back(4, 5, cluster="")
        self.assertEqual(self.one("wave", runs)["title"], "有个集群正在回收")

    def test_for_twenty_minutes(self):
        for ago in (4.9, 5, 19.9):  # as long as the pages call the cluster so
            self.assertEqual(self.one("wave", taken_back(ago, 5))["title"], "gpu_cluster_a 正在回收")
        self.none("wave", taken_back(20, 5))
        self.none("wave", taken_back(4, 4))
        # The same wave has the same id as long as it goes on.
        runs = taken_back(4, 5)
        self.assertEqual(self.one("wave", runs)["id"], self.one("wave", runs + taken_back(1, 3), NOW + MIN)["id"])

    def test_just_now(self):
        runs = [run("w%d" % i, -500, -400, -.2) for i in range(5)]
        self.assertTrue(self.one("wave", runs)["body"].startswith("近 1 分钟收回 5 张"))

    def test_no_advice(self):
        """Where to go instead depends on the job: the pages work it out, and a notice must not say something else."""
        quick = started(2000, 6, 20, B) + started(100, 6, 5, B)
        self.assertTrue(self.one("wave", taken_back(4, 5) + quick)["body"].endswith("都是 Agent RL 的。"))

    def test_two_clusters(self):
        found = of("wave", build(taken_back(4, 2) + taken_back(4, 5, user=YOU) + taken_back(3, 6, B)))
        self.assertEqual([(x["args"]["cluster"], x["level"]) for x in found], [(B, "critical"), (A, "warning")])


class WaveOverTests(Case):
    back = [run("n%d" % i, -90, -10, user=YOU, gpus=2) for i in range(3)]

    def test_over(self):
        x = self.one("wave_over", taken_back(34, 9) + taken_back(34, 2, user=YOU) + self.back)
        self.assertEqual((x["title"], x["metric"], x["level"], x["args"], x["since"]),
                         ("gpu_cluster_a 恢复开跑", "+6", "good", {"cluster": A}, NOW - 34 * MIN))
        self.assertEqual(x["body"], "上一次回收潮 34 分钟前结束，收回 11 张，其中我的 9 张。之后开跑的有 6 张还在跑。")
        self.none("wave", taken_back(34, 9) + self.back)

    def test_when(self):
        for ago, said in ((19.9, 0), (20, 1), (59.9, 1), (60, 0)):
            self.assertEqual(len(of("wave_over", build(taken_back(ago, 6) + self.back))), said, ago)
        # Nothing has started since, or it has not lasted, or it was on another cluster.
        self.none("wave_over", taken_back(34, 6))
        self.none("wave_over", taken_back(34, 6) + self.back[:1])
        self.none("wave_over", taken_back(34, 6) + [r._replace(ended=NOW - MIN, phase="succeeded") for r in self.back])
        self.none("wave_over", taken_back(34, 6) + [r._replace(started=NOW - 35 * MIN) for r in self.back])
        self.none("wave_over", taken_back(34, 6) + [r._replace(cluster=B) for r in self.back])
        self.none("wave_over", taken_back(34, 6) + [r._replace(quota="RESERVED") for r in self.back])
        three = taken_back(34, 6) + [r._replace(gpus=1) for r in self.back]
        self.assertEqual(self.one("wave_over", three)["metric"], "+3")
        # A new one has begun.
        found = build(taken_back(34, 6) + self.back + taken_back(2, 6))
        self.assertEqual((len(of("wave", found)), of("wave_over", found)), (1, []))

    def test_only_if_it_concerns_me(self):
        others = taken_back(34, 6, user=YOU) + self.back
        self.none("wave_over", others)
        self.assertIn("没有我的", self.one("wave_over", others + [run("q", -5)])["body"])
        self.none("wave_over", others + [run("q", -5, quota="RESERVED")])


class LeftTests(Case):
    """Work that was taken back and that nobody has asked for again."""
    other = run("other", -90, -80, label="rm-1")

    @staticmethod
    def lost(label, ago=33, ran=324, **kw):
        """A run that was taken back ``ago`` minutes ago after ``ran`` minutes."""
        return run("%s-%s" % (label, ago), -ago - ran - 9, -ago - ran, -ago, label=label, **kw)

    def test_one(self):
        x = self.one("left", [self.lost("longctx-64k-sparse-s1"), self.other])
        self.assertEqual(x, {
            "id": "left:%d" % (NOW - 33 * MIN), "kind": "left", "level": "warning", "metric": "1 个",
            "title": "longctx-64k-sparse-s1 没有再排队", "body": "33 分钟前被收回，跑了 5.4 小时。",
            "since": NOW - 33 * MIN, "page": "jobs", "args": {"job": "longctx-64k-sparse-s1-33:u1"},
            "runs": [{"key": "longctx-64k-sparse-s1-33:u1", "name": "longctx-64k-sparse-s1", "project": "other",
                      "state": "taken", "t": NOW - 33 * MIN}]})

    def test_several(self):
        runs = [self.other, self.lost("rm-9", 50, 90), self.lost("agent-7", 20, 600), self.lost("消融实验", 300, 61),
                self.lost("eval-5", 40, 120)]
        x = self.one("left", runs)
        self.assertEqual((x["title"], x["metric"], x["args"]),
                         ("4 个被收回的任务没有再排队", "4 个",
                          {"state": "taken", "left": 1, "only": 1, "pick": "agent-7~eval-5~rm-9~消融实验"}))
        self.assertEqual(x["body"], "agent-7 跑了 10 小时，eval-5 跑了 2 小时，还有 2 个。")
        self.assertEqual([(r["name"], r["project"], NOW - r["t"]) for r in x["runs"]],
                         [("agent-7", "agent", 1200), ("eval-5", "eval", 2400), ("rm-9", "rm", 3000)])
        self.assertEqual((x["since"], x["id"]), (NOW - 300 * MIN, "left:%d" % (NOW - 20 * MIN)))
        self.assertEqual(self.one("left", runs[1:4:2])["body"], "rm-9 跑了 1.5 小时，消融实验跑了 1 小时。")

    def test_the_names_it_opens(self):
        """The page 任务 shows just those that were counted, unless they are many or their names cannot be told apart."""
        for n, named in ((12, True), (13, False)):
            x = self.one("left", [self.other] + [self.lost("rm-%02d" % i, 20 + i, 90) for i in range(n)])
            self.assertEqual((x["metric"], "pick" in x["args"], "only" in x["args"]), ("%d 个" % n, named, named))
        x = self.one("left", [self.other, self.lost("rm-1~2"), self.lost("rm-3")])
        self.assertEqual(x["args"], {"state": "taken", "left": 1})

    def test_nothing_else_of_mine(self):
        self.assertEqual(self.one("left", [self.lost("agent-7")])["level"], "critical")
        self.assertEqual(self.one("left", [self.lost("agent-7"), self.other._replace(user=YOU)])["level"], "critical")
        self.assertEqual(self.one("left", [self.lost("agent-7"), run("q", -5, label="rm-1")])["level"], "warning")

    def test_when(self):
        for ago, ran, said in ((14.9, 324, 0), (15, 324, 1), (359, 324, 1), (361, 324, 0), (33, 60, 0), (33, 61, 1)):
            self.assertEqual(len(of("left", build([self.lost("agent-7", ago, ran)]))), said, (ago, ran))

    def test_what_was_not_taken_back(self):
        x = self.lost("agent-7")
        for kw in ({"phase": "succeeded"}, {"phase": "stopped"}, {"quota": "RESERVED"}, {"user": YOU},
                   {"started": None}, {"display_name": ""}):
            self.none("left", [x._replace(**kw)])
        # A name that the platform made up is never used again.
        self.none("left", [x._replace(name="pt-abcd1234", display_name="pt-abcd1234")])

    def test_put_back(self):
        x = self.lost("agent-7")
        for later in (run("n", -32), run("n", -32, -31), run("n", -5, -4), run("n", -32, -31, -20, "succeeded"),
                      run("n", -32, None, -20, "stopped"), run("n", -400, -390), run("n", -400, -390, -30, "stopped")):
            self.none("left", [x, later._replace(display_name="agent-7")])
            self.one("left", [x, later._replace(display_name="agent-7", user=YOU)])
            self.one("left", [x, later._replace(display_name="agent-8")])
        # What was over before does not count.
        self.one("left", [x, run("n", -900, -800, -700, "succeeded", label="agent-7")])

    def test_taken_back_again(self):
        """A name that has run in several goes, each of them taken back."""
        again = [self.lost("agent-7", 33, 20), self.lost("agent-7", 70, 50)]
        x = self.one("left", again)
        self.assertEqual((x["body"], x["args"]), ("33 分钟前被收回，前后跑了 1.2 小时。", {"job": "agent-7-33:u1"}))
        self.none("left", again[:1])
        self.none("left", [again[0], again[1]._replace(phase="stopped")])     # that one was stopped by hand
        self.none("left", [again[0], self.lost("agent-7", 450, 50)])          # this one is another story
        # A scheduler waits longer and longer after runs that die at once.
        self.none("left", [self.lost("agent-7", 33, 4.9), self.lost("agent-7", 70, 500)])
        self.one("left", [self.lost("agent-7", 33, 5), self.lost("agent-7", 70, 500)])

    def test_the_id_changes_when_another_one_joins(self):
        first, second = self.lost("agent-7", 60), self.lost("rm-9", 14)
        ids = [self.one("left", [first, second], NOW + minutes * MIN)["id"] for minutes in (0, .5, 1, 30)]
        self.assertEqual(ids, ["left:%d" % (NOW - ago * MIN) for ago in (60, 60, 14, 14)])
        # It is put back: nothing has got worse, so what was said of both holds for the one that is left.
        x = self.one("left", [first, second, run("n", 5, label="rm-9")], NOW + 30 * MIN)
        self.assertEqual((x["id"], x["metric"]), (ids[-1], "1 个"))

    def test_what_is_not_known(self):
        x = self.lost("agent-7", 20)
        # The list of jobs has not come since: it may have been put back long ago.
        old = {"jobs_active": {"updated_at": NOW - 6 * MIN, "ok": False, "fails": 1}}
        self.none("left", [x], sources=old)
        self.one("left", [x], sources={"jobs_active": {"updated_at": NOW - 4 * MIN}})
        # The history is still being read.
        for done, said in ((False, 0), (True, 1), (None, 1)):
            found = build([x], sources={"jobs_recent": {"backfill": {"done": done}}})
            self.assertEqual(len(of("left", found)), said, done)
        self.one("left", [x], sources={"jobs_recent": {"backfill": None}, "jobs_active": {"updated_at": None}})


class IdleCardsTests(Case):
    x, y = run("x", -90, -80, label="agent-1"), run("y", -90, -80, label="eval-1")
    z = run("z", -90, -80, gpus=2, label="eval-2")

    def test_two_kinds(self):
        """One notice for all of them, with the number that the pages show."""
        empty = samples(self.x, 90, (1, 5), (0, 4), (2, 3))
        held = samples(self.y, (3, 60), (4, 60)) + samples(self.z, 80, (0, 80), (0, 80), (0, 80), (0, 81))
        x, y, z = ({"key": key, "name": name, "project": pid, "state": state, "t": NOW - ago * MIN}
                   for key, name, pid, state, ago in (("x:u1", "agent-1", "agent", "idle", 11),
                                                      ("y:u1", "eval-1", "eval", "stall", 6),
                                                      ("z:u1", "eval-2", "eval", "stall", 16)))
        for some, title, metric, card, body, runs in (
                (empty, "1 张卡空着", "1 张", "x:u1|w0#0", "Agent RL 1 张，已经 11 分钟，利用率低于 5%。", [x]),
                (held, "2 张卡占着显存没在算", "2 张", "z:u1|w0#0",
                 "评测 2 张，最久的已经 16 分钟，显存平均占 70%，利用率低于 5%。", [z, y]),
                (empty + held, "3 张卡没在算", "3 张", "z:u1|w0#0",
                 "1 张空着，2 张占着显存。评测 2 张、Agent RL 1 张，最久的已经 16 分钟，利用率低于 5%。", [z, x, y])):
            found = self.one("idle_cards", [self.x, self.y, self.z], samples=some)
            self.assertEqual(found, {"id": "idle_cards", "kind": "idle_cards", "level": "warning", "title": title,
                                     "metric": metric, "body": body, "since": runs[0]["t"], "runs": runs,
                                     "page": "wall", "args": {"card": card}})
        self.assertEqual(self.one("idle_cards", [self.y], samples=samples(self.y, 90, (0, 63), (0, 61)))["body"],
                         "评测 1 张，已经 6 分钟，显存占 61%，利用率低于 5%。")

    def test_the_runs_of_many_cards(self):
        """A run with several of them is there once, and MOST_RUNS of the runs are enough."""
        runs = [run("r%d" % i, -90, -80, gpus=2, label="eval-%d" % i) for i in range(5)]
        some = [s for i, r in enumerate(runs) for gpu in (0, 1) for s in samples(r, 90, *(0,) * (2 + i + gpu), gpu=gpu)]
        x = self.one("idle_cards", runs, samples=some)
        self.assertEqual([(r["name"], (NOW - r["t"]) / MIN) for r in x["runs"]], [("eval-4", 31), ("eval-3", 26),
                                                                                  ("eval-2", 21)])
        self.assertEqual((x["metric"], x["since"], x["args"]), ("10 张", x["runs"][0]["t"], {"card": "r4:u1|w0#1"}))

    def test_further_back_than_the_samples(self):
        """The pages follow a card back over days, whatever they were given. So does this."""
        old, asked = self.x._replace(started=NOW - 300 * MIN), []

        def read(since, key):
            asked.append(key)
            return samples(old, *(90,) + (0,) * 30)
        some = {"samples": samples(old, 0, 0, 0), "older": analytics.LookBack(read, NOW)}
        x = self.one("idle_cards", [old], **some)
        self.assertEqual((x["since"], asked), (NOW - 146 * MIN, ["x:u1"]))
        self.assertIn("已经 2.4 小时", x["body"])

    def test_what_is_not_idle(self):
        for readings in ((0,), (0, 5), (0, 0, 90), (0, None), (None, None), ((0, None), (0, None))):
            self.none("idle_cards", [self.x], samples=samples(self.x, *readings))
        # Not mine, over, still loading, not seen for a while.
        self.none("idle_cards", [self.x._replace(user=YOU)], samples=samples(self.x, 0, 0))
        self.none("idle_cards", [self.x._replace(ended=NOW - 30, phase="stopped")], samples=samples(self.x, 0, 0))
        self.none("idle_cards", [self.x._replace(started=NOW - 14.9 * MIN)], samples=samples(self.x, 0, 0))
        settled = self.x._replace(started=NOW - 15 * MIN)
        self.assertEqual(len(of("idle_cards", build([settled], samples=samples(settled, 0, 0)))), 1)
        self.none("idle_cards", [self.x], samples=samples(self.x, 0, 0, last=16))
        self.assertEqual(len(of("idle_cards", build([self.x], samples=samples(self.x, 0, 0, last=14)))), 1)

    def test_memory_tells_which(self):
        for mem, title in ((9.9, "1 张卡空着"), (10, "1 张卡占着显存没在算")):
            x = self.one("idle_cards", [self.x], samples=samples(self.x, (0, 90), (0, mem)))
            self.assertEqual(x["title"], title)

    def test_a_job_that_is_being_recovered(self):
        """It still has its cards."""
        for phase in ("recovering", "stopping"):
            self.one("idle_cards", [self.x._replace(phase=phase)], samples=samples(self.x, 0, 0))

    def test_rare_rounds(self):
        """With ten minutes between the rounds a card is known for half an hour, whatever its samples say."""
        some = samples(self.x, 0, 0, last=16)
        self.none("idle_cards", [self.x], samples=some)
        self.one("idle_cards", [self.x], samples=some, period=600)

    def test_a_gap_ends_what_is_known(self):
        def body(x, *some):
            return self.one("idle_cards", [x], samples=[s for part in some for s in part])["body"]
        old = self.x._replace(started=NOW - 300 * MIN)
        # Low ninety minutes ago and low now: nobody looked in between, and it may have been low all the time.
        self.assertIn("至少 6 分钟", body(old, samples(old, 0, 0, last=90), samples(old, 0, 0)))
        self.assertIn("至少 11 分钟", body(old, samples(old, 0, 0, 0)))
        self.assertIn("已经 6 分钟", body(old, samples(old, 90, 0, 0)))
        # The first sample of a run comes minutes after its start.
        young = self.x._replace(started=NOW - 20 * MIN)
        self.assertIn("已经 11 分钟", body(young, samples(young, 0, 0, 0)))
        # The longest of several counts.
        some = samples(old, 0, 0, 0) + samples(self.y, 90, 0, 0)
        self.assertIn("最久的至少 11 分钟", self.one("idle_cards", [old, self.y], samples=some)["body"])
        # As long as another that is known in full, or longer.
        some, both = [old._replace(key="a:u1"), young._replace(key="b:u1")], []
        for x, y in (some, some[::-1]):
            both += [self.one("idle_cards", [x, y], samples=samples(x, 0, 0, 0) + samples(y, 0, 0, 0))["body"]]
        self.assertEqual([body.count("最久的至少 11 分钟") for body in both], [1, 1])

    def test_many_projects(self):
        labels = "agent-1", "rm-1", "eval-1", "eval-2", "7b"
        runs = [run("r%d" % i, -90, -80, label=label) for i, label in enumerate(labels)]
        x = self.one("idle_cards", runs, samples=[s for r in runs for s in samples(r, 0, 0)])
        self.assertTrue(x["body"].startswith("评测 2 张、Agent RL 1 张、其他 1 张等，最久的"), x["body"])


class StandardIdleTests(Case):
    mine = {"reserved_quota_gpus": 1}
    before = run("std", -400, -390, -144, "succeeded", quota="RESERVED")

    def test_idle(self):
        queue = [run("q%d" % i, -9, gpus=2) for i in range(3)]
        x = self.one("standard_idle", [self.before] + queue, mine=self.mine)
        self.assertEqual((x["title"], x["metric"], x["level"], x["page"], x["args"], x["since"]),
                         ("标准卡空着", "2.4 小时", "warning", "jobs", {"state": "queued"}, NOW - 144 * MIN))
        # Requests for two GPUs do not fit.
        self.assertEqual(x["body"], "已经空了 2.4 小时。它不会被收回，适合放长任务。")
        x = self.one("standard_idle", [self.before] + queue + [run("one", -9), run("two", -9)], mine=self.mine)
        self.assertEqual(x["body"], "已经空了 2.4 小时。排队的请求里有 2 个放得下，可以拿一个改用标准资源。")

    def test_only_running_work(self):
        x = self.one("standard_idle", [run("r", -90, -80)], mine=self.mine)
        self.assertEqual((x["body"], x["metric"], x["since"]), ("最近没有用过。它不会被收回，适合放长任务。", "1 张", None))

    def test_nothing_to_say(self):
        r = run("r", -90, -80)
        self.none("standard_idle", [r])                                       # the quota is not known
        self.none("standard_idle", [r], mine={"reserved_quota_gpus": 0})
        self.none("standard_idle", [self.before], mine=self.mine)             # no work at all
        self.none("standard_idle", [self.before, r._replace(user=YOU)], mine=self.mine)
        self.none("standard_idle", [r, run("s", -9, -8, quota="RESERVED")], mine=self.mine)
        self.none("standard_idle", [r, run("s", -9, quota="RESERVED")], mine=self.mine)
        self.none("standard_idle", [r, run("s", -90, -80, -9.9, quota="RESERVED")], mine=self.mine)
        just = run("s", -90, -80, -10, quota="RESERVED")
        self.assertEqual(self.one("standard_idle", [r, just], mine=self.mine)["metric"], "10 分钟")

    def test_a_job_without_an_end(self):
        # It is over, whenever that was, and does not hold the card.
        lost = run("s", -90, -80, quota="RESERVED")._replace(phase="unknown")
        self.assertEqual(self.one("standard_idle", [run("r", -90, -80), lost], mine=self.mine)["metric"], "1 张")
        self.none("standard_idle", [lost], mine=self.mine)

    def test_debug_jobs_do_not_use_it(self):
        debug = [run("d", -90, -80, quota="RESERVED", cluster=DEBUG), run("e", -9, quota="RESERVED", cluster=DEBUG)]
        self.assertEqual(self.one("standard_idle", debug, mine=self.mine)["metric"], "1 张")

    def test_an_instance_may_use_it(self):
        def app(**kw):
            return dict({"mine": True, "cluster": A, "gpus": 1, "ready": 1, "state": "RUNNING"}, **kw)
        r = run("r", -90, -80)
        self.none("standard_idle", [r], mine=self.mine, cci_apps=[app(), app()])
        for other in ({"ready": 0}, {"gpus": 0}, {"mine": False}, {"cluster": DEBUG}):
            self.assertEqual(len(of("standard_idle", build([r], mine=self.mine, cci_apps=[app(**other)]))), 1, other)
        x = self.one("standard_idle", [r], mine={"reserved_quota_gpus": 4}, cci_apps=[app(gpus=2)])
        self.assertEqual(x["title"], "2 张标准卡空着")

    def test_a_larger_quota(self):
        used, four = run("s", -90, -80, quota="RESERVED"), {"reserved_quota_gpus": 4}
        x = self.one("standard_idle", [used, run("q", -9)], mine=four)
        self.assertEqual((x["title"], x["metric"], x["body"]),
                         ("3 张标准卡空着", "3 张", "排队的请求里有 1 个放得下，可以拿一个改用标准资源。"))
        self.assertEqual(self.one("standard_idle", [used], mine=four)["body"], "它不会被收回，适合放长任务。")
        self.assertEqual(self.one("standard_idle", [used._replace(gpus=3)], mine=four)["title"], "1 张标准卡空着")
        # A standard request waits: whatever it waits for, the quota is not forgotten.
        self.none("standard_idle", [used, run("t", -9, quota="RESERVED")], mine=four)

    def test_a_request_that_was_given_up(self):
        gone = run("t", -30, None, -1, "stopped", quota="RESERVED")
        runs = [self.before, gone, run("r", -90, -80)]
        self.assertEqual(self.one("standard_idle", runs, mine=self.mine)["metric"], "2.4 小时")


class EasyTests(Case):
    def test_easy(self):
        x = self.one("easy", cluster(A, 45, 19))
        self.assertEqual((x["title"], x["metric"], x["level"], x["args"]),
                         ("gpu_cluster_a 现在好抢", "19 分钟", "good", {"cluster": A}))
        self.assertEqual((x["body"], x["since"], x["runs"]),
                         ("所有人近 3 小时开跑 60 张，现在要等 19 分钟，一般等 45 分钟。", None, []))

    def test_my_requests(self):
        world = cluster(A, 45, 19) + cluster(B, 60, 60)
        self.assertIn("我有 2 张在别处排队。", self.one("easy", world + [run("q", -9, gpus=2, cluster=B)])["body"])
        # They are all there already; a debug request is no reason to go elsewhere.
        self.none("easy", world + [run("q", -9)])
        self.none("easy", world + [run("q", -9), run("d", -9, cluster=DEBUG, quota="RESERVED")])
        self.assertIn("我有 1 张在别处排队。", self.one("easy", world + [run("q", -9), run("p", -9, cluster=B)])["body"])
        # A standard request waits for my quota, not for the cluster.
        self.assertNotIn("别处", self.one("easy", world + [run("p", -9, cluster=B, quota="RESERVED")])["body"])

    def test_where_a_card_does_not_stay(self):
        """A is quick and takes its cards back after an hour, B is slow and lets them run: /api/spot says B."""
        gone = [r._replace(ended=r.started + HOUR, phase="failed") for r in started(1900, 45, 300)]
        world, q = gone + cluster(A, 45, 12) + cluster(B, 60, 60), run("q", -9, gpus=2, cluster=B)
        spot = analytics.spot_answer(world, Grouper(RULES), NOW, 72, ME)
        self.assertEqual(spot["submit"]["cluster"], B)
        body = self.one("easy", world + [q])["body"]
        self.assertNotIn("在别处排队", body)
        self.assertTrue(body.endswith("一般等 45 分钟。现在提交，24 小时里大约能跑 %s，gpu_cluster_b 能跑 23 小时。" % analytics.span_text(
            60 * spot["clusters"][0]["first_day_h"])), body)
        self.assertIn("gpu_cluster_b 能跑 23 小时。", self.one("easy", world)["body"])  # also when nothing of mine waits
        # What waits on a third one, where a card does not stay either, would gain by it.
        third = [r._replace(key="c" + r.key, cluster="gpu-cluster-c") for r in gone + cluster(A, 60, 60)]
        body = self.one("easy", world + third + [q, run("p", -9, cluster="gpu-cluster-c")])["body"]
        self.assertIn("我有 1 张在别处排队。现在提交，24 小时里大约能跑", body)

    def test_not_with_a_quicker_one_beside_it(self):
        # Twice as quick as usual, and still ten times as slow as the other.
        slow = cluster(A, 600, 300)
        self.none("easy", slow + cluster(B, 30, 30))
        self.assertEqual(self.one("easy", slow + cluster(B, 900, 900))["args"], {"cluster": A})
        # The quicker one takes its GPUs back at the moment.
        busy = cluster(B, 30, 30) + taken_back(3, 50, B, YOU)
        self.assertEqual(self.one("easy", slow + busy)["args"], {"cluster": A})

    def test_usual_only_where_it_differs(self):
        self.assertEqual(self.one("easy", cluster(A, 9, 8))["body"], "所有人近 3 小时开跑 60 张，现在要等 8 分钟。")
        self.none("easy", cluster(A, 45, 44))


class HardTests(Case):
    queue = [run("q%d" % i, -30, label="rm-1") for i in range(13)]

    def test_hard(self):
        x = self.one("hard", cluster(A, 60, 192) + cluster(B, 19, 19) + self.queue)
        self.assertEqual((x["title"], x["metric"], x["level"], x["args"]),
                         ("gpu_cluster_a 现在难抢", "3.2 小时", "warning", {"cluster": A}))
        self.assertEqual(x["body"], "我有 13 张在这里排队。现在要等 3.2 小时，一般等 1 小时。gpu_cluster_b 现在要等 19 分钟。")
        self.assertNotIn("等了 " + x["metric"], x["body"])  # by these words the pages know what the figure is
        self.assertIsNone(x["since"])

    def test_a_quicker_one_that_takes_its_cards_back(self):
        gone = [r._replace(ended=r.started + HOUR, phase="failed") for r in started(1900, 19, 300, B)]
        x = self.one("hard", cluster(A, 60, 192) + gone + cluster(B, 19, 19) + self.queue)
        self.assertRegex(x["body"], "gpu_cluster_b 现在要等 19 分钟，不过交到那里，24 小时里大约能跑 [0-9.]+ 小时，这里能跑 2[0-9] 小时。$")

    def test_hardly_any_starts(self):
        x = self.one("hard", cluster(A, 60, None) + cluster(B, 19, 19) + self.queue + [run("y", -400, user=YOU)])
        self.assertEqual((x["metric"], x["body"]), (
            "6.7 小时", "我有 13 张在这里排队。近 3 小时几乎没有要 1 张的请求开跑，最久的请求已经等了 6.7 小时。"
            "gpu_cluster_b 现在要等 19 分钟。"))
        self.assertIn("等了 " + x["metric"], x["body"])

    def test_a_lucky_few(self):
        # Three and a large one were started after five minutes, but they are few of those that asked.
        world = started(2000, 60, 20) + started(100, 5, 3) + started(100, 5, 1, gpus=8) + self.queue + [
            run("y", -400, user=YOU), run("two", -90, user=YOU, gpus=2), run("std", -900, user=YOU, quota="RESERVED")]
        x = self.one("hard", world + cluster(B, 19, 19) + [run("other", -900, user=YOU, cluster=B, gpus=4)])
        self.assertEqual((x["metric"], x["body"]), (
            "6.7 小时", "我有 13 张在这里排队。近 3 小时开跑 11 张，还有 16 张在排队，最久的已经等了 6.7 小时，平时一般等 1 小时。"
            "gpu_cluster_b 现在要等 19 分钟。"))
        # Longer than anybody has waited: it is quicker at any other place that goes on as usual.
        self.assertTrue(self.one("hard", world + cluster(B, 90, 90))["body"].endswith("gpu_cluster_b 现在要等 1.5 小时。"))

    def test_the_quickest_other_place(self):
        # One start in three hours is no median; the younger request on B says that B goes on as usual.
        world = cluster(A, 60, None) + started(100, 300, 1, A) + cluster(B, 19, None) + cluster("gpu-cluster-c", 25, 25)
        world += [run("b", -5, user=YOU, cluster=B), run("mine", -9, cluster=B)] + self.queue
        self.assertEqual(self.one("hard", world + [run("y", -400, user=YOU)])["body"], "我有 13 张在这里排队。"
                         "近 3 小时几乎没有要 1 张的请求开跑，最久的请求已经等了 6.7 小时。gpu_cluster_b 现在要等 19 分钟。")

    def test_only_when_there_is_a_better_place(self):
        hard = cluster(A, 60, 192)
        self.none("hard", hard + self.queue)
        self.none("hard", hard + cluster(B, 19, 19))                                       # I have nothing there
        self.none("hard", hard + cluster(B, 19, 19) + [run("q", -30, quota="RESERVED")])
        self.none("hard", hard + cluster(B, 30, 90) + self.queue)                          # hard as well
        self.none("hard", hard + cluster(B, 19, 19) + taken_back(3, 50, B, YOU) + self.queue)
        self.none("hard", hard + cluster(B, 300, 300) + self.queue)                        # as slow as always

    def test_an_answer_from_a_moment_ago(self):
        # The request that had waited longest has started since.
        world = cluster(A, 60, None) + cluster(B, 19, 19) + self.queue[:1]
        spot = analytics.spot_answer(world + [run("y", -400, user=YOU)], Grouper(RULES), NOW, 72, ME)
        self.assertEqual(self.one("hard", world, spot=spot)["metric"], "30 分钟")

    def test_said_once(self):
        found = build(cluster(A, 60, 192) + cluster(B, 45, 19) + self.queue + [run("old", -600)])
        self.assertEqual((len(of("hard", found)), of("easy", found)), (1, []))
        # Which request is late is another matter, and the pages mark it there as well.
        self.assertEqual([x["args"]["job"] for x in of("overdue", found)], ["old:u1"])


class OverdueTests(Case):
    # Of a hundred requests eighty started within 160 minutes.
    world = [run("s%d" % i, -900, -900 + 2 * i, user=YOU) for i in range(1, 101)]

    def test_one(self):
        x = self.one("overdue", self.world + [run("q", -240, label="agent-grpo-12")])
        self.assertEqual((x["id"], x["title"], x["metric"], x["page"], x["args"]),
                         ("overdue", "有个请求等得太久", "4 小时", "jobs", {"state": "queued", "job": "q:u1"}))
        self.assertEqual(x["body"], "agent-grpo-12 在 gpu_cluster_a 等了 4 小时，"
                                    "那里要 1 张的请求，一半等 1.7 小时以内，八成等 2.7 小时以内。")
        self.assertEqual((x["since"], x["runs"]), (NOW - 240 * MIN, [
            {"key": "q:u1", "name": "agent-grpo-12", "project": "agent", "state": "queued", "t": NOW - 240 * MIN}]))

    def test_the_size_it_is_compared_with(self):
        four = [run("f%d" % i, -900, -900 + 5 * i, user=YOU, gpus=4) for i in range(1, 31)]
        q = run("q", -400, label="agent-moe", gpus=4)
        self.assertIn("那里要 4 张的请求，一半等 1.3 小时以内，八成等 2.1 小时以内。", self.one("overdue", self.world + four + [q])["body"])
        # Those for another number of cards wait differently, and the page of the request does not compare it with them.
        two = [r._replace(key="two" + r.key, gpus=2) for r in four]
        self.none("overdue", self.world + four[:8] + two + [q])
        self.assertEqual(len(of("overdue", build(self.world + four[:9] + two + [q]))), 1)
        self.assertIn("那里要 1 张的请求，一半等 1.7 小时以内，八成等 2.7 小时以内。",
                      self.one("overdue", self.world + [q._replace(quota="RESERVED"), run("p", -400)])["body"])

    def test_the_figures_of_the_page(self):
        """What /api/forecast gives as usual for the request is what the notice says."""
        runs = self.world + [run("q", -300)]
        usual = analytics.forecast_answer(runs, Grouper(RULES), NOW, ME)["jobs"][0]["usual"]
        self.assertIn("一半等 %s以内，八成等 %s以内" % (analytics.span_text(usual["p50"]), analytics.span_text(usual["p80"])),
                      self.one("overdue", runs)["body"])

    def test_several(self):
        name = "eval-a-very-long-name-for-an-experiment-%d"
        x = self.one("overdue", self.world + [run("q%d" % i, -600 - i, label=name % i) for i in range(3)])
        self.assertEqual((x["title"], x["metric"], x["args"]), ("3 个请求等得太久", "10 小时", {"state": "queued"}))
        self.assertEqual([(r["key"], (NOW - r["t"]) / MIN) for r in x["runs"]], [("q2:u1", 602), ("q1:u1", 601),
                                                                                ("q0:u1", 600)])
        self.assertTrue(x["body"].startswith("最久的 eval-a-very-long-name-for-…nt-2 在 gpu_cluster_a 等了 10 小时，"),
                        x["body"])

    def test_the_rule_of_the_pages(self):
        """isLate in js/core/queue.js, which has ``usual`` from /api/forecast: the notice counts what the pages mark."""
        rnd = random.Random(7)
        for _ in range(20):
            asked = [(rnd.choice((A, B)), rnd.choice((1, 2, 8)), rnd.randint(5, 900)) for _ in range(12)]
            runs = [run("s%d" % i, -ago, -ago + min(ago - 1, rnd.expovariate(1 / 90.0)), user=YOU, cluster=c, gpus=n)
                    for i, (c, n, ago) in enumerate((rnd.choice((A, B)), rnd.choice((1, 2, 8)), rnd.randint(9, 15000))
                                                    for _ in range(90))]
            runs += [run("q%d" % i, -ago, cluster=c, gpus=n) for i, (c, n, ago) in enumerate(asked)]
            runs.append(run("mine", -900, quota="RESERVED"))
            late = [j["key"] for j in analytics.forecast_answer(runs, Grouper(RULES), NOW, ME)["jobs"]
                    if j["key"] != "mine:u1" and (j["usual"] or {}).get("n", 0) >= 10
                    and j["usual"]["p80"] is not None and j["waited_min"] > max(30, j["usual"]["p80"])]
            found = of("overdue", build(runs))
            self.assertEqual(int(found[0]["title"].split()[0]) if len(late) > 1 else len(found), len(late))

    def test_one_figure_for_both(self):
        """"一半等 45 分钟以内，八成等 45 分钟以内" says the same thing twice."""
        x = self.one("overdue", started(2000, 45, 20) + [run("q", -90)])
        self.assertTrue(x["body"].endswith("等了 1.5 小时，那里要 1 张的请求，八成等 45 分钟以内。"), x["body"])

    def test_not_overdue(self):
        self.none("overdue", self.world + [run("q", -160)])
        self.none("overdue", self.world + [run("q", -600, user=YOU)])
        self.none("overdue", self.world + [run("q", -600, gpus=0)])
        self.none("overdue", self.world[:8] + [run("q", -600)])      # too few to tell
        self.assertEqual(len(of("overdue", build(self.world[:9] + [run("q", -600)]))), 1)
        quick = [run("s%d" % i, -900, -899, user=YOU) for i in range(40)]
        self.none("overdue", quick + [run("q", -29)])                # nobody minds half an hour
        self.assertEqual(len(of("overdue", build(quick + [run("q", -31)]))), 1)


class QuickFailTests(Case):
    def crashes(self, n, ago=5, lasted=2, **kw):
        kw = dict({"label": "rm-1"}, **kw)
        return [run("c-%s-%d" % (kw["label"], i), -ago - i - 9, -ago - i - lasted, -ago - i, **kw) for i in range(n)]

    def usual(self, dead, alive):
        """Runs of others in the days before, and how many of them died at once."""
        return [run("u%d" % i, -900 - i, -800 - i, -797 - i, user=YOU) for i in range(dead)] + [
            run("v%d" % i, -900 - i, -800 - i, -400, "succeeded", user=YOU) for i in range(alive)]

    def test_a_project_that_crashes(self):
        x = self.one("quick_fail", self.crashes(6) + [run("ok", -50, -40, label="rm-9")] + self.usual(8, 32))
        self.assertEqual((x["id"], x["title"], x["metric"], x["level"], x["page"], x["args"]),
                         ("quick_fail:rm", "奖励模型一开跑就失败", "6 个", "warning", "timeline",
                          {"project": "rm", "from": NOW - 3600, "to": NOW}))
        self.assertEqual((x["since"], x["runs"]), (NOW - 10 * MIN, []))  # the first of them
        self.assertEqual(x["body"], "近 1 小时开跑 7 个，6 个在 5 分钟内失败，别的任务平时有 20% 会这样。先看日志。")
        # What is not known is not said.
        x = self.one("quick_fail", self.crashes(6))
        self.assertEqual(x["body"], "近 1 小时开跑 6 个，6 个在 5 分钟内失败。先看日志。")
        x = self.one("quick_fail", self.crashes(6) + self.usual(0, 40))
        self.assertEqual(x["body"], "近 1 小时开跑 6 个，6 个在 5 分钟内失败，别的任务平时几乎不会这样。先看日志。")

    def test_what_was_tried(self):
        # Runs that started a moment ago may still fail, those before the last hour do not count.
        young = [run("y%d" % i, -9, -4, label="rm-9") for i in range(4)] + [run("old", -99, -70, label="rm-9")]
        x = self.one("quick_fail", self.crashes(5) + young + self.usual(4, 36))
        self.assertTrue(x["body"].startswith("近 1 小时开跑 5 个，5 个在 5 分钟内失败"), x["body"])

    def test_it_is_not_a_wave(self):
        found = build(self.crashes(8) + self.usual(0, 40))
        self.assertEqual((len(of("quick_fail", found)), of("wave", found)), (1, []))

    def test_three_in_the_last_hour(self):
        usual = self.usual(0, 40)
        self.assertEqual(len(of("quick_fail", build(self.crashes(3) + usual))), 1)
        self.none("quick_fail", self.crashes(2) + usual)
        self.none("quick_fail", self.crashes(3, ago=58) + usual)            # one of them is longer ago
        self.none("quick_fail", self.crashes(3, lasted=5) + usual)
        self.none("quick_fail", self.crashes(3, phase="stopped") + usual)
        self.none("quick_fail", self.crashes(3, user=YOU) + usual)
        self.none("quick_fail", self.crashes(2) + self.crashes(2, label="eval-1") + usual)
        self.assertEqual(len(of("quick_fail", build(self.crashes(3, quota="RESERVED") + usual))), 1)

    def test_a_wave_explains_it(self):
        # Others lost theirs at the same time.
        others = [run("y%d" % i, -500, -400, -6 - i, user=YOU) for i in range(5)]
        found = build(self.crashes(6) + self.usual(0, 40) + others)
        self.assertEqual((of("quick_fail", found), len(of("wave", found))), ([], 1))
        # On another cluster it explains nothing, and a standard job is never taken back.
        self.assertEqual(len(of("quick_fail", build(self.crashes(6, cluster=B) + others))), 1)
        self.assertEqual(len(of("quick_fail", build(self.crashes(6, quota="RESERVED") + others))), 1)
        # What ended less than five minutes before or after belongs to the wave.
        others = [run("y%d" % i, -500, -400, -18, user=YOU) for i in range(5)]
        for ago, said in ((13, 1), (13.1, 0), (18, 0), (22.9, 0), (23, 1)):
            crashes = [r._replace(started=NOW - (ago + 2) * MIN, ended=NOW - ago * MIN) for r in self.crashes(3)]
            self.assertEqual(len(of("quick_fail", build(crashes + others))), said, ago)

    def test_where_it_happens_all_the_time(self):
        # A third of all runs die at once on this cluster, so three of nine are no news.
        lasting = [run("l%d" % i, -50, -40, label="rm-9") for i in range(6)]
        self.none("quick_fail", self.crashes(3) + lasting + self.usual(20, 40))
        self.none("quick_fail", self.crashes(3) + self.usual(20, 40))
        self.none("quick_fail", self.crashes(6) + self.usual(20, 40))
        self.assertEqual(len(of("quick_fail", build(self.crashes(7) + self.usual(20, 40)))), 1)

    def test_what_chance_brings_every_day(self):
        """It is asked for every project again and again: what is as rare as one in a hundred comes every day."""
        lasting = [run("l%d" % i, -50, -40, label="rm-9") for i in range(6)]
        self.none("quick_fail", self.crashes(3) + lasting + self.usual(2, 38))       # three of nine, one in twenty
        self.assertEqual(len(of("quick_fail", build(self.crashes(5) + lasting + self.usual(2, 38)))), 1)

    def test_the_other_pages_say_the_same(self):
        """What is a crash here is no wave on the page of the clusters, and the other way round."""
        for n, dead in ((8, 0), (8, 8), (5, 30)):
            runs = self.crashes(n) + self.usual(dead, 40 - dead)
            found, g = build(runs), Grouper(RULES)
            g.fit([r for r in runs if r.user == ME], NOW)
            spot = analytics.spot_answer(runs, g, NOW, 1, ME)
            self.assertEqual((len(of("wave", found)), len(of("quick_fail", found))),
                             (len(spot["waves"]), 1 - len(spot["waves"])), (n, dead))
            self.assertEqual(spot["clusters"][0]["mood"] == "reclaiming", bool(spot["waves"]))

    def test_what_is_usual(self):
        crash, here = self.crashes(3), self.usual(0, 40)
        often = self.usual(20, 20)
        # A project that has crashed for days does not get used to it.
        long = [r._replace(started=r.started - DAY, ended=r.ended - DAY) for r in self.crashes(40)]
        self.assertEqual(len(of("quick_fail", build(crash + long + here))), 1)
        # Other clusters and the other quota say nothing.
        self.assertEqual(len(of("quick_fail", build(crash + here + [r._replace(cluster=B) for r in often]))), 1)
        self.assertEqual(len(of("quick_fail", build(crash + here + [r._replace(quota="RESERVED") for r in often]))), 1)
        self.none("quick_fail", crash + often)
        # A handful of runs is no measure. Then one in ten is taken for usual, and three of six are not many.
        self.assertEqual(len(of("quick_fail", build(crash + self.usual(10, 5)))), 1)
        lasting = [run("l%d" % i, -50, -40, label="rm-9") for i in range(3)]
        self.none("quick_fail", crash + lasting)
        self.assertEqual(len(of("quick_fail", build(crash + lasting + here))), 1)
        # Three failures among sixty runs are no news even where nobody else has any.
        self.none("quick_fail", crash + here + [run("l%d" % i, -50, -40, label="rm-9") for i in range(57)])


class LowProjectTests(Case):
    runs = [run("e%d" % i, -90, -80, label="eval-1") for i in range(6)]

    def build(self, *utils, **kw):
        """The findings when each of the runs has a card with this utilisation."""
        some = [s for r, u in zip(self.runs, utils) for s in samples(r, (u, 63), (u, 63), **kw)]
        return build(self.runs, samples=some)

    def test_low(self):
        x, = of("low_project", self.build(12, 12, 12, 13, 13, 13))
        self.assertEqual((x["id"], x["title"], x["metric"], x["page"], x["args"]),
                         ("low_project:eval", "评测平均利用率偏低", "12%", "wall", {"project": "eval"}))
        self.assertEqual(x["body"], "6 张卡平均利用率只有 12%，显存平均占 63%。")

    def test_not_low(self):
        for utils in ((30, 30, 30, 30), (12, 12, 12), (0, 40, 40, 40, 40, 40), (90, 20, 20, 20), (None,) * 6):
            self.assertEqual(of("low_project", self.build(*utils)), [], utils)
        self.assertEqual(len(of("low_project", self.build(29, 29, 29, 29))), 1)
        # Still loading.
        young = [r._replace(started=NOW - 10 * MIN) for r in self.runs]
        self.none("low_project", young, samples=[s for r in young for s in samples(r, 12, 12)])

    def test_idle_cards_say_it_already(self):
        found = self.build(0, 0, 0, 0, 80, 80)
        self.assertEqual((of("low_project", found), len(of("idle_cards", found))), ([], 1))
        self.assertEqual(of("low_project", self.build(0, 0, 0, 0, 0, 0)), [])
        # The ones that do compute are low too: both are true.
        found = self.build(0, 0, 0, 20, 20, 20)
        self.assertEqual((of("low_project", found)[0]["metric"], len(of("idle_cards", found))), ("10%", 1))


class UsageDeltaTests(Case):
    def days(self, now, before, label="agent-1"):
        """Runs that used so many GPU hours in the last 24 h and in the 24 h before."""
        return [run("n" + label, -now * 60 / 10.0 - 9, -now * 60 / 10.0, 0, "stopped", 10, label=label),
                run("b" + label, -3000, -1500 - before * 60 / 10.0, -1500, "stopped", 10, label=label)]

    def test_more(self):
        x = self.one("usage_delta", self.days(118, 100), coverage_from=0)
        self.assertEqual((x["title"], x["metric"], x["level"], x["page"]), ("卡时比前一天多 18%", "+18%", "info", "usage"))
        self.assertEqual(x["body"], "近 24 小时 118 卡时，再往前 24 小时 100。")

    def test_less(self):
        x = self.one("usage_delta", self.days(50, 100) + self.days(30, 20, "rm-1"), coverage_from=0)
        self.assertEqual((x["title"], x["metric"]), ("卡时比前一天少 33%", "−33%"))
        self.assertEqual(x["body"], "近 24 小时 80 卡时，再往前 24 小时 120。主要是 Agent RL，少了 50。")

    def test_many_times_more(self):
        x = self.one("usage_delta", self.days(170, 50), coverage_from=0)
        self.assertEqual((x["title"], x["metric"]), ("卡时是前一天的 3.4 倍", "×3.4"))

    def test_nothing_to_say(self):
        self.none("usage_delta", self.days(114, 100), coverage_from=0)
        self.assertEqual(len(of("usage_delta", build(self.days(115, 100), coverage_from=0))), 1)
        self.assertEqual(len(of("usage_delta", build(self.days(85, 100), coverage_from=0))), 1)
        self.none("usage_delta", self.days(20, 10), coverage_from=0)        # hardly anything
        self.none("usage_delta", self.days(200, 0), coverage_from=0)
        # The days are not known in full.
        self.none("usage_delta", self.days(200, 100))
        self.none("usage_delta", self.days(200, 100), coverage_from=NOW - 2 * DAY + 1)
        self.assertEqual(len(of("usage_delta", build(self.days(200, 100), coverage_from=NOW - 2 * DAY))), 1)


class AfsTests(Case):
    now = time.mktime((2026, 12, 22, 11, 0, 0, 0, 0, -1))

    def afs(self, pct, days=None, growth=None, spread=0.0):
        """``spread``: how many days earlier or later it may be, in steps of 0.1 TB."""
        full = (None, None) if days is None else (self.now + (days - spread) * DAY, self.now + (days + spread) * DAY)
        return {"used_pct": pct, "days_to_full": days, "growth_bytes_per_day": growth, "used_text": "1.7 TB",
                "quota_text": "2.2 TB", "step_bytes": 1024 ** 4 // 10, "full_from": full[0], "full_to": full[1]}

    def test_soon_full(self):
        x = self.one("afs", now=self.now, afs=self.afs(77.7, 13.2, 38.4 * 1024 ** 3))
        self.assertEqual((x["title"], x["metric"], x["level"], x["page"], x["since"]),
                         ("AFS 约 01-04 写满", "约 01-04", "warning", "storage", None))
        self.assertEqual(x["body"], "已用 78%，1.7 TB / 2.2 TB，最近每天增加约 38 GB。")
        x = self.one("afs", now=self.now, afs=self.afs(94, .4, 300 * 1024 ** 3))
        self.assertEqual((x["title"], x["metric"], x["level"]), ("AFS 今天写满", "今天", "critical"))

    def test_the_day_is_not_exact(self):
        """After that day running jobs fail, so the early end of the span is told."""
        why = "平台按 0.1 TB 一档报用量，所以写满的日子有几天出入。"
        for days, spread, title, metric in ((4.2, 3, "AFS 约 12-26 写满，最早 12-23", "约 12-26"),
                                            (4.2, 4.1, "AFS 约 12-26 写满，最早今天", "约 12-26"),
                                            (4.2, 9, "AFS 约 12-26 写满，最早今天", "约 12-26"),
                                            (4.2, .1, "AFS 约 12-26 写满", "约 12-26"),
                                            (.5, .5, "AFS 今天写满", "今天"), (0, 0, "AFS 今天写满", "今天")):
            x = self.one("afs", now=self.now, afs=self.afs(77.7, days, 38.4 * 1024 ** 3, spread))
            self.assertEqual((x["title"], x["metric"], x["body"].endswith("GB。" + why)), (title, metric, "最早" in title))
        # A backend that does not know the span.
        x = self.one("afs", now=self.now, afs=dict(self.afs(77.7, 4.2, 5, 3), full_from=None, full_to=None))
        self.assertEqual(x["title"], "AFS 约 12-26 写满")

    def test_nearly_full(self):
        x = self.one("afs", afs=self.afs(91.2, None, -41e9))
        self.assertEqual((x["title"], x["metric"], x["body"]),
                         ("AFS 已用 91%", "91%", "已用 91%，1.7 TB / 2.2 TB，最近每天减少约 38 GB。"))
        x = self.one("afs", afs=self.afs(100.0, 0.0, 5))
        self.assertEqual((x["title"], x["body"]), ("AFS 写满了", "已用 100%，1.7 TB / 2.2 TB，最近每天增加不到 1 GB。"))
        # Rounded as the pages do it.
        self.assertEqual([self.one("afs", afs=self.afs(pct))["metric"] for pct in (85.5, 86.5, 95.45)],
                         ["86%", "87%", "95%"])

    def test_levels(self):
        for pct, days, level in ((84.9, None, None), (85, None, "warning"), (94.9, 14, "warning"),
                                 (95, None, "critical"), (10, 14, "warning"), (10, 14.1, None), (10, 3, "critical"),
                                 (10, 3.1, "warning")):
            found = of("afs", build(now=self.now, afs=self.afs(pct, days)))
            self.assertEqual([x["level"] for x in found], [level] if level else [], (pct, days))
        self.none("afs", afs=self.afs(None))
        self.none("afs", afs=None)

    def test_sizes(self):
        self.assertEqual([insights._size_text(x * 1024 ** 3) for x in (.2, 1, 4.6, 38.4, 384, 1234, 4000)],
                         ["不到 1 GB", "1 GB", "5 GB", "38 GB", "380 GB", "1.2 TB", "3.9 TB"])


class HotTests(Case):
    x, y = run("x", -90, -80, gpus=2, label="agent-grpo-12"), run("y", -90, -80)

    def test_hot(self):
        some = samples(self.x, 90, temp=85) + samples(self.x, 90, gpu=1, temp=88.4) + samples(self.y, 90, temp=84.9)
        x = self.one("hot", [self.x, self.y], samples=some)
        self.assertEqual((x["title"], x["metric"], x["level"], x["page"], x["args"]),
                         ("2 张卡 85 °C 以上", "88 °C", "warning", "wall", {"show": "temp", "card": "x:u1|w0#1"}))
        self.assertEqual(x["body"], "最热的是 agent-grpo-12 的第 2 张卡，近半小时最高 88 °C。")
        self.assertEqual((x["since"], x["runs"]), (NOW - MIN, [
            {"key": "x:u1", "name": "agent-grpo-12", "project": "agent", "state": "running", "t": NOW - MIN}]))
        # The matrix knows the card by the same name.
        cards = analytics.matrix_answer([self.x], some, Grouper(RULES), NOW, 6, ME)["cards"]
        self.assertIn(x["args"]["card"], [c["key"] for c in cards])
        self.assertEqual(self.one("hot", [self.y], samples=samples(self.y, 9, temp=86))["body"],
                         "agent-1，近半小时最高 86 °C。")
        # A card can be hot from the start.
        young = self.y._replace(started=NOW - 3 * MIN)
        self.assertEqual(len(of("hot", build([young], samples=samples(young, 9, temp=86)))), 1)

    def test_a_card_around_the_limit(self):
        """One that reads 84 and 86 in turn is hot, and stays so: the notice must not come and go with every reading."""
        course = [86 if i % 4 == 1 else 84 for i in range(24)]
        some = [s for i, temp in enumerate(course) for s in samples(self.y, 90, temp=temp, last=1 + 5 * (23 - i))]
        for ago in range(0, 60, 5):
            now = NOW - ago * MIN
            x = self.one("hot", [self.y], now, samples=[s for s in some if s[0] <= now])
            self.assertEqual((x["metric"], x["args"]["card"]), ("86 °C", "y:u1|w0#0"))
            # Only a card that is at the limit at this moment is said to be.
            self.assertEqual((x["title"], x["body"]),
                             ("1 张卡 85 °C 以上", "agent-1，近半小时最高 86 °C。") if x["since"] == now - MIN or ago % 20 == 10
                             else ("1 张卡近半小时到过 85 °C", "agent-1，近半小时最高 86 °C，现在 84 °C。"))
            # Since the first of these readings, however long it was cooler before the last.
            self.assertEqual(x["since"], some[1][0])

    def test_since_when(self):
        def since(*temps):
            some = [s for i, t in enumerate(reversed(temps)) for s in samples(self.y, 90, temp=t, last=1 + 5 * i)][::-1]
            return (NOW - self.one("hot", [self.y], samples=some)["since"]) / MIN
        self.assertEqual(since(70, 90, 90, 90), 11)
        self.assertEqual(since(90, None, 90), 11)
        self.assertEqual(since(90, *(70,) * 5 + (90,)), 31)     # it is never cooler for longer than half an hour
        self.assertEqual(since(90, *(70,) * 6 + (90,)), 1)

    def test_not_hot(self):
        self.none("hot", [self.x], samples=samples(self.x, 90, temp=84.9) + samples(self.x, 90, gpu=1, temp=None))
        self.none("hot", [self.x], samples=samples(self.x, 90, temp=99, last=20))
        self.none("hot", [self.x], samples=samples(self.x, 90, temp=99, last=31) + samples(self.x, 90, temp=70))


class StaleTests(Case):
    def source(self, fails, **kw):
        return dict({"ok": False, "enabled": True, "fails": fails, "error": "no answer within 20 s.",
                     "error_kind": "timeout", "updated_at": NOW - 130}, **kw)

    def test_stale(self):
        x = self.one("stale", sources={"jobs_active": self.source(4), "afs": self.source(2)})
        self.assertEqual((x["id"], x["title"], x["metric"], x["level"], x["page"]),
                         ("stale:jobs_active", "取不到活跃任务", "4 轮", "critical", "settings"))
        self.assertEqual(x["since"], NOW - 130)
        self.assertEqual(x["body"], 
                         "连续 4 轮没取到。连不上平台，检查网络：no answer within 20 s。页面上是 2 分钟前的数据。")
        x = self.one("stale", sources={"afs": self.source(3, error=None, error_kind=None, updated_at=None)})
        self.assertEqual((x["title"], x["level"], x["body"]), ("取不到 AFS 用量", "warning", "连续 3 轮没取到。"))

    def test_not_stale(self):
        self.none("stale", sources={"jobs_active": self.source(2), "cci": self.source(9, enabled=False),
                                    "afs": {"ok": None, "fails": 0}, "jobs_recent": {}})


class BuildTests(Case):
    def everything(self):
        """A bad day: every rule but ``wave_over`` has something to say."""
        runs = cluster(A, 60, 192) + cluster(B, 45, 19) + cluster("gpu-cluster-c", 50, 5)
        runs += [run("q%d" % i, -30) for i in range(3)] + [run("old", -3000, cluster=B)]
        runs += [run("w%d" % i, -900, -800, -3, cluster="gpu-cluster-d") for i in range(6)]
        runs += [LeftTests.lost("rm-%d" % i, 40 + i) for i in (7, 8, 9)]
        runs += [run("c%d" % i, -30, -9 - i, -6 - i, label="rm-1", cluster=B) for i in range(6)]
        cards = [run("e%d" % i, -900, -300, label="eval-1", gpus=1) for i in range(8)]
        some = [s for r in cards[:3] for s in samples(r, 0, 0)] + samples(cards[3], (0, 1), (0, 1))
        some += samples(cards[4], 15, temp=90) + [s for r in cards[5:] for s in samples(r, 20)]
        yesterday = [run("y%d" % i, -2700, -2600, -1700, "stopped", 8, cluster=DEBUG) for i in range(4)]
        return dict(runs=runs + cards + yesterday, samples=some, coverage_from=0, mine={"reserved_quota_gpus": 1},
                    afs={"used_pct": 88.0}, sources={"jobs_active": {"fails": 3}, "cci": {"fails": 5, "error": "超时"}})

    def test_the_most_important_first(self):
        old, insights.MOST = insights.MOST, 99
        try:
            found = build(**self.everything())
        finally:
            insights.MOST = old
        self.assertEqual([(x["level"], x["kind"]) for x in found], [
            ("critical", "stale"), ("critical", "wave"), ("warning", "quick_fail"), ("warning", "left"),
            ("warning", "idle_cards"), ("warning", "standard_idle"), ("warning", "hard"), ("warning", "overdue"),
            ("warning", "low_project"),
            ("warning", "hot"), ("warning", "afs"), ("warning", "stale"),
            ("info", "usage_delta")])
        self.assertEqual(build(**self.everything()), found[:8])

    def test_form(self):
        kinds = set(k for some in insights.ORDER.values() for k in some)
        found = build(**self.everything())
        self.assertEqual([x["kind"] for x in found if x["runs"]], ["left", "idle_cards", "overdue"])
        for x in found:
            self.assertEqual(set(x), {"id", "kind", "level", "title", "body", "metric", "since", "runs", "page",
                                      "args"})
            self.assertTrue(x["since"] is None or NOW - 10 * DAY < x["since"] <= NOW and isinstance(x["since"], int), x)
            for r in x["runs"]:
                self.assertEqual(set(r), {"key", "name", "project", "state", "t"})
                self.assertIsInstance(r["t"], int)
            self.assertIn(x["kind"], kinds)
            self.assertIn(x["page"], ("spot", "wall", "timeline", "usage", "storage", "jobs", "settings"))
            for text in (x["title"], x["body"], x["metric"]):
                self.assertNotRegex(text, "[!！]|None|nan|%s|%d|  |。。|你|疑似|多半|预计|（|；|90%")
                self.assertNotIn(ME, text)
            self.assertTrue(x["body"].endswith("。"))
            json.dumps(x, allow_nan=False)

    def test_ids_are_unique(self):
        ids = [x["id"] for x in build(**self.everything())]
        self.assertEqual(len(set(ids)), len(ids))

    def test_titles_fit(self):
        long = "a-very-long-name-of-a-computing-cluster-"
        rename = {A: long + "01", B: long + "02"}
        parts = self.everything()
        parts["runs"] = [r._replace(cluster=rename[r.cluster], cluster_display=rename[r.cluster])
                         if r.cluster in rename else r for r in parts["runs"]]
        g = Grouper([{"id": "eval", "name": "名字长得放不下的项目" * 2, "prefixes": ["eval-"], "slot": 0},
                     {"id": "rm", "name": "a-project-with-a-very-long-name", "prefixes": ["rm-"], "slot": 1}])
        found = insights.build(dict(parts, me=ME, grouper=g), NOW)
        for x in found:
            self.assertLessEqual(insights._width(x["title"]), 18, x["title"])
        title = insights._titled(long + "01", "现在难抢")
        self.assertEqual((title, insights._width(title)), ("a-very-long-name-of-a…r-01 现在难抢", 18))
        self.assertEqual(insights._titled("x" * 27, "现在难抢"), "x" * 27 + " 现在难抢")
        self.assertEqual(insights._titled("奖励模型", "一开跑就失败"), "奖励模型一开跑就失败")
        self.assertIn("a-project-with-a-…name 一开跑就失败", [x["title"] for x in found])

    def test_nothing_known(self):
        self.assertEqual(insights.build({}, NOW), [])
        names = ("me", "grouper", "runs", "samples", "mine", "cci_apps", "afs", "sources", "coverage_from", "spot")
        self.assertEqual(insights.build(dict.fromkeys(names), NOW), [])

    def test_without_an_account(self):
        parts = self.everything()
        kinds = {x["kind"] for x in insights.build(dict(parts, me=""), NOW)}
        self.assertTrue(kinds <= {"wave", "easy", "afs", "stale"}, kinds)

    def test_an_answer_at_hand_is_used(self):
        parts = dict(self.everything(), me=ME, grouper=Grouper(RULES))
        spot = analytics.spot_answer(parts["runs"], parts["grouper"], NOW, 72, ME)
        self.assertEqual(insights.build(dict(parts, spot=spot), NOW), insights.build(parts, NOW))

    def test_a_crash_loop_among_ten_thousand_runs(self):
        rnd = random.Random(3)
        runs = [run("r%d" % i, -t - 60, -t, -t + rnd.randrange(1, 60), user=(ME, YOU)[i % 2], cluster=(A, B)[i % 3 > 0])
                for i, t in enumerate(rnd.randrange(130, 10000) for _ in range(10000))]
        runs += [run("c%d" % i, -60, -i / 10.0 - 5, -i / 10.0 - 4, label="rm-1", cluster=(A, B)[i % 2])
                 for i in range(500)]
        start = time.process_time()
        self.assertEqual(self.one("quick_fail", runs, coverage_from=0)["metric"], "500 个")
        # About a tenth of a second; the limit leaves room for a slow computer.
        self.assertLess(time.process_time() - start, 2)

    def test_odd_records(self):
        rnd = random.Random(7)
        for _ in range(40):
            runs = []
            for i in range(60):
                times = [rnd.choice((None, -rnd.randrange(300))) for _ in range(3)]
                phase = rnd.choice(("queued", "running", "failed", "stopped", "succeeded", "recovering", "unknown"))
                r = run("r%d" % i, *times, phase, rnd.choice((0, 1, 8)), rnd.choice(("SPOT", "RESERVED", "UNKNOWN")),
                        rnd.choice((A, B, DEBUG, "")), rnd.choice((ME, YOU)), rnd.choice(("", "agent-1", "rm-1")))
                runs.append(r if phase not in ("queued", "running", "recovering") else r._replace(ended=None))
            some = [s for r in runs
                    for s in samples(r, rnd.choice((0, 50, None)), rnd.choice((0, (0, 1), (0, None), None)))]
            json.dumps(build(runs, samples=some, coverage_from=0, mine={"reserved_quota_gpus": 1}), allow_nan=False)


if __name__ == "__main__":
    unittest.main()
