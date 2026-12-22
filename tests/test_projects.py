import json
import unittest

from _util import NOW

from scpanel.projects import MIN_RUNS, SLOTS, Grouper, first_word, own_name
from scpanel.store import Run

HOUR, DAY = 3600.0, 86400.0
AGENT = {"id": "agent", "name": "Agent RL", "prefixes": ["agent-", "agt-"]}
RM = {"id": "rm", "name": "奖励模型", "prefixes": ["rm-"]}


def run(display_name, ended=NOW - HOUR, created=None, name="pt-demo0001"):
    """One run of mine; ``ended`` None for an active one."""
    created = (NOW if ended is None else ended) - 2 * HOUR if created is None else created
    return Run(name + ":u1", name, "u1", display_name, "L900000001", "gpu-cluster-a", "gpu_cluster_a", "SPOT",
               1, 0, 1, created, created + 60, ended, "running" if ended is None else "succeeded")


def runs(word, ended=NOW - HOUR, n=MIN_RUNS):
    """Enough finished runs of one project."""
    return [run("%s-%d" % (word, i), ended) for i in range(n)]


def slots(g):
    return {p["id"]: p["slot"] for p in g.projects() if p["slot"] is not None}


def ids(g):
    return [p["id"] for p in g.projects()]


def fitted(rules, rs, saved=None, now=NOW):
    g = Grouper(rules, saved)
    g.fit(rs, now)
    return g


class FirstWordTests(unittest.TestCase):
    def test_names_of_experiments(self):
        for name, word in (("agent-grpo-1", "agent"), ("Agent_RL", "Agent"), ("rm.v2", "rm"), ("eval", "eval"),
                           ("sft7b-lr1e-4.seed3", "sft7b"), ("a-1", "a"), ("x" * 16 + "-1", "x" * 16),
                           ("agent-" + "7" * 57, "agent"), ("eval-训练集", "eval"),
                           ("longctx-128k-math-code-tool-use-long-warmup", "longctx")):
            self.assertEqual(first_word(name), word, name)

    def test_a_numbered_letter_is_the_letter(self):
        for name, word in (("k7-lr3e4", "k"), ("k8_b", "k"), ("K7", "K"), ("k0.eval", "k"), ("k001-1", "k"),
                           # These are names: more than one letter, or more than a number after it.
                           ("demo3-sft", "demo3"), ("rm2-1", "rm2"), ("k7x-1", "k7x"), ("k7demo", "k7demo")):
            self.assertEqual(first_word(name), word, name)

    def test_names_without_a_word(self):
        for name in ("", "7b-sft", "-x", "_agent", "训练-1", "agent训练-1", "x" * 17 + "-1", "agent+1", "\nagent-1"):
            self.assertIsNone(first_word(name), name)

    def test_sentences_and_addresses(self):
        for name in ("agent rl", "agent-1 (copy)", "agent/rl", "agent\\rl", "agent:rl", "agent：rl", "agent-1\n",
                     "agent-" + "7" * 58,  # 64 characters
                     "please-do-not-leave-idle-cards-on-this-cluster",
                     "Your.job.uses.too.many.cards.please.stop.it",
                     "docs.example.com", "www.example.org", "read-docs.example.cn-first", "Rules-at-Example.APP"):
            self.assertIsNone(first_word(name), name)
        # A dot alone does not make an address.
        self.assertEqual(first_word("rm.common-1"), "rm")
        self.assertEqual(first_word("eval-v1.compact"), "eval")


class GroupingTests(unittest.TestCase):
    def test_the_longest_beginning_wins(self):
        long = {"id": "long", "name": "长", "prefixes": ["Agent-Long", "longctx"]}
        for rules in ([AGENT, long, RM], [RM, long, AGENT]):  # in any order
            g = Grouper(rules)
            for name, pid in (("agent-1", "agent"), ("AGT-1", "agent"), ("agent-long-1", "long"), ("agent-lon", "agent"),
                              ("LongCtx128k", "long"), ("rm-1", "rm")):
                self.assertEqual(g.of(name), pid, name)
        # Of two rules with the same beginning the first has the job, whatever else they have.
        same = {"id": "same", "name": "同", "prefixes": ["agent-long", "agent-longest-"]}
        for rules, pid in (([long, same], "long"), ([same, long], "same")):
            self.assertEqual(Grouper(rules).of("agent-long-1"), pid)
        self.assertEqual(Grouper([long, same]).of("agent-longest-1"), "same")

    def test_the_job_name_counts_without_a_display_name(self):
        g = Grouper([AGENT, RM])
        self.assertEqual(g.of("", "rm-0001"), "rm")
        self.assertEqual(g.of("agent-1", "rm-0001"), "agent")
        self.assertEqual(g.of(None, None), "other")

    def test_a_rule_may_name_a_sentence(self):
        g = Grouper([{"id": "msg", "name": "留言", "prefixes": ["please"]}])
        self.assertEqual(g.of("please read docs.example.com"), "msg")

    def test_automatic_groups(self):
        g = fitted([RM], runs("Agent") + runs("eval", n=2) + [run("tool-1", None), run("rm-1"), run("sweep")])
        self.assertEqual([g.of(n) for n in ("agent-9", "AGENT", "agent_x.1", "tool-7", "rm-2")],
                         ["agent", "agent", "agent", "tool", "rm"])
        # Two finished runs are not enough, and one is not either.
        self.assertEqual([g.of(n) for n in ("eval-1", "sweep", "agent rl", "new-1", "")], ["other"] * 5)
        self.assertEqual(g.projects(), [
            {"id": "rm", "name": "奖励模型", "slot": 0, "auto": False},
            {"id": "tool", "name": "tool", "slot": 1, "auto": True},
            {"id": "agent", "name": "Agent", "slot": 2, "auto": True},
            {"id": "other", "name": "其他", "slot": None, "auto": True}])
        self.assertEqual([g.name_of(pid) for pid in ("rm", "agent", "other", "gone")], ["奖励模型", "Agent", "其他", "gone"])

    def test_the_job_name_forms_no_group(self):
        names = ["pt-demo000%d" % i for i in range(5)]
        # Without a display name the platform shows the name it made up.
        for rs in ([run("", name=n) for n in names], [run(n, name=n) for n in names], [run("", name="agent-1")] * 3):
            self.assertEqual(ids(fitted([], rs)), ["other"])
        g = fitted([{"id": "raw", "name": "没起名", "prefixes": ["pt-demo"]}], [run(n, name=n) for n in names])
        self.assertEqual(ids(g), ["raw"])  # unless a rule asks for them
        # A display name that only looks like one, and a job name that somebody chose, are names.
        self.assertEqual(ids(fitted([], [run("pt-baseline", name=n) for n in names])), ["pt"])
        self.assertEqual(ids(fitted([], [run("eval-long", None, name="eval-long")])), ["eval"])

    def test_own_name(self):
        for display, name, own in (("agent-1", "pt-demo0001", "agent-1"), ("agent-1", "agent-1", "agent-1"),
                                   ("pt-demo0001", "pt-demo0001", None), ("", "pt-demo0001", None), (None, "x", None),
                                   ("pt-demo0001", "pt-demo0002", "pt-demo0001")):
            self.assertEqual(own_name(display, name), own, (display, name))

    def test_name_as_first_written(self):
        rs = [run("agent-2", None, created=NOW - HOUR), run("Agent-0", created=NOW - 3 * DAY, ended=NOW - 2 * DAY),
              run("AGENT-1", created=NOW - DAY)]
        g = fitted([], rs)
        self.assertEqual(g.projects()[0]["name"], "Agent")
        self.assertEqual(g.saved()["agent"]["name"], "Agent")
        # Later the first run is pruned; the name stays.
        self.assertEqual(fitted([], [rs[0], rs[2]], g.saved()).projects()[0]["name"], "Agent")

    def test_other_is_listed_only_when_used(self):
        g = fitted([], runs("agent"))
        self.assertEqual(ids(g), ["agent"])
        g.of("someone's note")
        self.assertEqual(ids(g), ["agent", "other"])
        g.fit(runs("agent"), NOW)
        self.assertEqual(ids(g), ["agent"])
        for name in ("other-1", "Other"):  # not a project of that name
            g = fitted([], [run(name, None)])
            self.assertEqual((ids(g), g.of(name)), (["other"], "other"))

    def test_a_narrowed_rule_leaves_the_rest_to_a_group_of_its_own(self):
        rule = {"id": "agent", "name": "Agent RL", "prefixes": ["agent-rl-"]}
        g = fitted([rule], [run("agent-rl-1", None), run("agent-sft-1", None)])
        self.assertEqual((g.of("agent-rl-2"), g.of("agent-sft-2")), ("agent", "agent-auto"))
        self.assertEqual([(p["id"], p["name"], p["auto"]) for p in g.projects()],
                         [("agent", "Agent RL", False), ("agent-auto", "agent", True)])

    def test_nothing_to_group(self):
        g = Grouper(None)
        g.fit([], NOW)
        self.assertEqual((g.projects(), g.saved(), g.of("agent-1")), ([], {}, "other"))


class SlotTests(unittest.TestCase):
    def names(self, n):
        return ["p%s" % "abcdefghijkl"[i] for i in range(n)]

    def test_a_project_keeps_its_slot(self):
        g = fitted([], runs("eval", NOW - DAY) + runs("agent"))
        self.assertEqual(slots(g), {"agent": 0, "eval": 1})  # the latest first
        saved = json.loads(json.dumps(g.saved()))
        self.assertEqual(saved["eval"], {"slot": 1, "seen": NOW - DAY - NOW % HOUR})
        # After a restart, with eval busy and two more: the old ones keep their place.
        rs = runs("eval", None) + runs("agent") + runs("rm", None) + runs("tool")
        self.assertEqual(slots(fitted([], rs, saved)), {"agent": 0, "eval": 1, "rm": 2, "tool": 3})

    def test_a_passing_job_gives_its_slot_back(self):
        g = fitted([], [run("try-1", None)] + runs("eval"))
        self.assertEqual(slots(g), {"try": 0, "eval": 1})
        self.assertEqual([p for p, v in g.saved().items() if v.get("new")], ["try"])
        # It is over: one run is no project, and the gap is filled first.
        rs = [run("try-1")] + runs("eval") + runs("rm", None)
        g = fitted([], rs, g.saved())
        self.assertEqual((slots(g), g.of("try-1")), ({"rm": 0, "eval": 1}, "other"))
        # The same when it ended, and was pruned, while the panel was closed.
        saved = fitted([], [run("try-1", None)] + runs("eval")).saved()
        self.assertEqual(slots(fitted([], runs("eval"), saved)), {"eval": 1})

    def test_a_project_at_rest_outlives_its_runs(self):
        # eval ends; its runs are pruned one by one, in hours that other runs share. It keeps its
        # colour and stays a project: the days it ran on must not change afterwards.
        busy = [run("agent-1", NOW + n * HOUR / 2) for n in range(-4, 4 * 48)]
        rest = [run("eval-1", NOW - n * 5 * HOUR) for n in range(4)]
        saved, left = None, set()
        for n in range(4 * 24):
            now = NOW + n * HOUR
            rs = [r for r in busy + rest if now - DAY <= r.ended <= now]  # kept for one day
            g = fitted([], rs, saved, now)
            left.add(sum(1 for r in rs if r.display_name == "eval-1"))
            self.assertEqual((slots(g), g.of("eval-2")), ({"agent": 0, "eval": 1}, "eval"), left)
            saved = json.loads(json.dumps(g.saved()))
        self.assertEqual(left, {0, 1, 2, 3, 4})

    def test_nothing_is_lost_while_the_runs_are_missing(self):
        g = fitted([], runs("eval") + runs("agent", None))
        before = g.saved()
        g.fit([], NOW)  # say, before the first answer of the platform
        self.assertEqual(g.saved(), before)

    def test_largest_first_among_equals(self):
        g = fitted([], runs("aa", None, 1) + runs("bb", None, 5) + runs("cc", None, 3))
        self.assertEqual(slots(g), {"bb": 0, "cc": 1, "aa": 2})

    def test_slots_are_known_before_the_first_fit(self):
        saved = fitted([], runs("agent") + runs("eval")).saved()
        g = Grouper([RM], saved)
        self.assertEqual([g.of(n) for n in ("agent-1", "eval-1", "rm-1", "new-1")], ["agent", "eval", "rm", "other"])
        self.assertEqual(slots(g), {"agent": 0, "eval": 1, "rm": 2})

    def test_runs_that_were_pruned_leave_the_colour(self):
        saved = fitted([], runs("old", NOW - DAY) + runs("agent")).saved()
        now = NOW + 20 * DAY
        g = fitted([], runs("agent", now - HOUR) + runs("agent", now - 14 * DAY), saved, now)
        self.assertEqual(slots(g), {"agent": 0, "old": 1})
        self.assertEqual(slots(fitted([], runs("old", None), g.saved(), now))["old"], 1)

    def test_a_ninth_project_waits_for_a_slot(self):
        names, late = self.names(SLOTS), runs("late", None)
        rs = [r for n, p in enumerate(names) for r in runs(p, NOW - HOUR * n)]
        g = fitted([], rs)
        self.assertEqual(slots(g), {p: n for n, p in enumerate(names)})
        # Within three days nobody has to move.
        for now in (NOW, NOW + 2.5 * DAY):
            g.fit(rs + late, now)
            self.assertEqual((g.of("late-1"), ids(g)[-1], len(slots(g))), ("other", "other", SLOTS))
        # Later the project not seen for longest makes room. It is `other` then,
        now = NOW + 4 * DAY
        g.fit(rs + late, now)
        self.assertEqual((g.of("late-1"), slots(g)["late"]), ("late", SLOTS - 1))
        self.assertEqual(g.of(names[-1] + "-1"), "other")
        # until it runs again and takes the place of the next one.
        g.fit(rs + late + runs(names[-1], None), now)
        self.assertEqual((slots(g)[names[-1]], slots(g)["late"]), (SLOTS - 2, SLOTS - 1))

    def test_projects_at_rest_do_not_swap(self):
        names = self.names(SLOTS + 2)
        rs = [r for n, p in enumerate(names) for r in runs(p, NOW - 5 * DAY - n * HOUR)]
        g = fitted([], rs)
        before = slots(g)
        self.assertEqual(sorted(before), names[:SLOTS])  # those seen last
        for i in range(5):
            g = fitted([], rs, g.saved(), NOW + i * HOUR)
            self.assertEqual(slots(g), before)

    def test_rules_with_a_slot_get_it(self):
        saved = fitted([], runs("eval") + runs("tool", NOW - DAY)).saved()
        self.assertEqual({k: v["slot"] for k, v in saved.items()}, {"eval": 0, "tool": 1})
        g = Grouper([dict(RM, slot=0), dict(AGENT, slot=5)], saved)
        self.assertEqual(slots(g), {"rm": 0, "tool": 1, "agent": 5})
        g.fit(runs("eval") + runs("tool", NOW - DAY), NOW)
        self.assertEqual(slots(g), {"rm": 0, "tool": 1, "eval": 2, "agent": 5})
        # Nobody takes a fixed slot, however long its project rests.
        busy = [r for p in self.names(SLOTS) for r in runs(p, None)]
        g.fit(busy, NOW + 30 * DAY)
        self.assertEqual((slots(g)["rm"], slots(g)["agent"], len(slots(g))), (0, 5, SLOTS))

    def test_a_rule_goes_before_an_automatic_group(self):
        names = self.names(SLOTS)
        rs = [r for p in names for r in runs(p, None)]
        saved = fitted([], rs).saved()
        g = fitted([RM], rs, saved)
        self.assertEqual(sorted(slots(g)), names)  # without a job a rule can wait
        g.fit(rs + [run("rm-1")], NOW)
        self.assertEqual((g.of("rm-2"), slots(g)["rm"], g.of("pa-1")), ("rm", 0, "other"))
        # A rule without jobs makes room, but not one that has some.
        rules = [{"id": p, "name": p, "prefixes": [p]} for p in names]
        g = fitted(rules, rs[MIN_RUNS:] + runs("tool", None))
        self.assertEqual((slots(g)["tool"], g.of("pa-1")), (0, "other"))
        g.fit(rs + runs("tool", None), NOW)
        self.assertEqual((slots(g)["pa"], g.of("tool-1")), (0, "other"))

    def test_more_rules_than_slots(self):
        names = self.names(SLOTS + 2)
        rules = [{"id": p, "name": p, "prefixes": [p + "-"]} for p in names]
        g = Grouper(rules)
        self.assertEqual(slots(g), {p: n for n, p in enumerate(names[:SLOTS])})
        g.fit([run(p + "-1", None) for p in names[2:]], NOW)
        self.assertEqual(sorted(slots(g)), sorted(names[2:]))  # those that have jobs
        self.assertEqual(slots(g)[names[2]], 2)

    def test_a_group_that_gets_a_rule_keeps_its_colour(self):
        rs = runs("agt") + runs("agent", None) + runs("eval", None)
        saved = fitted([], rs).saved()
        self.assertEqual({k: v["slot"] for k, v in saved.items()}, {"agent": 0, "eval": 1, "agt": 2})
        g = fitted([AGENT], rs, saved)
        self.assertEqual(slots(g), {"agent": 0, "eval": 1})  # agt is part of agent now, and its slot is free
        self.assertEqual(g.projects()[0]["name"], "Agent RL")
        # And back again when the rule is deleted.
        self.assertEqual(slots(fitted([], rs, g.saved())), {"agent": 0, "eval": 1, "agt": 2})
        # A rule with an id of its own leaves nothing behind either.
        rule = dict(AGENT, id="agent-rl")
        saved = fitted([rule], rs).saved()
        self.assertEqual(slots(Grouper([], saved)), {"eval": 1})
        self.assertEqual(sorted(slots(fitted([], rs, saved))), ["agent", "agt", "eval"])
        self.assertEqual(slots(Grouper([], Grouper([RM]).saved())), {})  # it never had a job

    def test_numbered_rounds_are_one_project(self):
        rs = [run("k%d-seed%d" % (n, n % 3)) for n in range(40, 90)]
        g = fitted([], rs)
        self.assertEqual(g.projects(), [{"id": "k", "name": "k", "slot": 0, "auto": True}])
        # A rule for some of the rounds leaves the others together, one for all of them leaves nothing.
        tens = {"id": "sixties", "name": "六十几", "prefixes": ["k6"]}
        self.assertEqual(slots(fitted([tens], rs, g.saved())), {"k": 0, "sixties": 1})
        self.assertEqual(slots(fitted([tens], [r for r in rs if r.display_name[1] == "6"], g.saved())), {"sixties": 1})

    def test_a_group_gives_its_slot_to_the_rule_that_took_its_jobs(self):
        rs = runs("agt", None) + runs("agto")
        saved = fitted([], rs).saved()
        self.assertEqual({k: v["slot"] for k, v in saved.items()}, {"agt": 0, "agto": 1})
        for prefix, left in (("agt-", ["agto"]), ("ag", []), ("agt-1", ["agt", "agto"]), ("agto-", ["agt"]),
                             ("AGT", []), ("agt-x", ["agt", "agto"])):
            g = fitted([{"id": "mine", "name": "我的", "prefixes": [prefix]}], rs, saved)
            self.assertEqual([p["id"] for p in g.projects() if p["auto"]], left, prefix)

    def test_saved_changes_once_an_hour_at_most(self):
        start = NOW - NOW % HOUR
        rs = runs("agent", None)
        g = fitted([], rs, now=start)
        first = g.saved()
        self.assertEqual(first, {"agent": {"slot": 0, "seen": start}})
        g.fit(rs, start + HOUR - 1)
        self.assertEqual(g.saved(), first)
        g.fit(rs, start + HOUR)
        self.assertEqual(g.saved(), {"agent": {"slot": 0, "seen": start + HOUR}})

    def test_broken_saved_values_are_ignored(self):
        good = {"slot": 3, "seen": NOW - HOUR}
        saved = {"agent": good, "a": None, "b": {"slot": 8, "seen": NOW}, "c": {"slot": "1", "seen": NOW},
                 "d": {"slot": True, "seen": NOW}, "e": {"slot": 2}, "f": {"slot": 2, "seen": "now"},
                 "g": {"slot": 3, "seen": NOW}, "h": {"slot": 1, "seen": NOW, "name": 5}}
        g = Grouper([], saved)
        self.assertEqual(g.projects(), [{"id": "h", "name": "h", "slot": 1, "auto": True},
                                        {"id": "agent", "name": "agent", "slot": 3, "auto": True}])
        for broken in ([], "x", 5, {}):
            self.assertEqual(Grouper([], broken).projects(), [])
        # A time in the future (the clock was wrong) does not hold a slot for ever.
        g = fitted([], runs("eval"), {"agent": {"slot": 0, "seen": NOW + 99 * DAY}})
        self.assertLessEqual(max(v["seen"] for v in g.saved().values()), NOW)


if __name__ == "__main__":
    unittest.main()
