"""Projects: groups of my jobs, found by the display name.

The rules in the configuration come first: of those that match a name the one with the longest
beginning has it, wherever it stands. A name that no rule matches is grouped by its first word
(``agent-grpo-1`` goes to ``agent``), so projects can be told apart before anything is set up. Every
project has one of eight colours, its slot, and keeps it; what is left over is ``other``.
"""

import functools
import re

SLOTS = 8
OTHER, OTHER_NAME = "other", "其他"
# An automatic group needs this many runs; a single one is enough while it is active.
MIN_RUNS = 3
# A slot can pass to another project once its own has not been seen for this long.
KEEP_SECONDS = 3 * 86400.0

# Names of experiments are short. Longer ones, and those with more words, are sentences: a job can
# be renamed to leave its owner a message.
MAX_NAME = 63
MAX_WORDS = 7
_FIRST_WORD_RE = re.compile(r"([A-Za-z][A-Za-z0-9]{0,15})(?:[-_.]|\Z)")
# White space, slashes and colons, or a host name.
_PROSE_RE = re.compile(r"[\s/\\:：]|[a-z0-9]\.(?:com|net|org|cn|app|io)(?![a-z0-9])", re.I)
_SEPARATOR_RE = re.compile(r"[-_.]+")
# The name the platform makes up for a job. One submitted without a display name shows it instead.
_MADE_UP_RE = re.compile(r"pt-[a-z0-9]{8,}")
# What the id of an automatic group looks like (see Grouper._find).
_AUTO_ID_RE = re.compile(r"[a-z][a-z0-9]{0,15}(?:-auto)*")


def first_word(display_name):
    """The word an automatic group takes its name from, or None for names that form no group.

    One letter and a number (``k7``, ``k8``) count the rounds of one thing: the word is the letter."""
    m = _FIRST_WORD_RE.match(display_name)
    if m is None or len(display_name) > MAX_NAME or _PROSE_RE.search(display_name):
        return None
    if len([w for w in _SEPARATOR_RE.split(display_name) if len(w) > 1 and w.isalpha()]) > MAX_WORDS:
        return None
    word = m.group(1)
    return word[0] if word[1:].isdigit() else word


def own_name(display_name, name):
    """The name that somebody gave a job, None for one that goes by what the platform made up."""
    made_up = not display_name or (display_name == name and _MADE_UP_RE.fullmatch(name) is not None)
    return None if made_up else display_name


def _hour(t):
    """Whole hours are exact enough for "last seen", and what is saved changes once an hour at most."""
    return int(t // 3600) * 3600


class _Group:
    """The runs of one project, as Grouper.fit counts them."""

    def __init__(self):
        self.runs, self.active, self.seen = 0, False, 0
        self.name, self.first = None, None  # the word as the earliest run wrote it

    @property
    def large(self):
        """Whether these runs alone make a project of an automatic group."""
        return self.active or self.runs >= MIN_RUNS

    def add(self, run, word, now):
        self.runs += 1
        self.active = self.active or run.ended is None
        self.seen = max(self.seen, _hour(now if run.ended is None else min(run.ended, now)))
        created = run.created or 0.0
        if self.first is None or created < self.first:
            self.name, self.first = word, created


class Grouper:
    """Says which project a run of mine belongs to, and which colour a project has.

    ``rules`` is the configuration's ``projects``. ``saved`` is what :meth:`saved` returned last
    time (kv ``ws:project_slots``), so that the colours survive a restart."""

    def __init__(self, rules, saved=None):
        rules = list(rules or ())
        self._rules = [(r["id"], tuple(p.lower() for p in r["prefixes"])) for r in rules]
        self._rule_names = {r["id"]: r["name"] for r in rules}
        self._fixed = {r["id"]: r["slot"] for r in rules if r.get("slot") is not None}
        self._slots = dict(self._fixed)
        self._seen, self._names = {}, {}  # when each project was last seen; how automatic ones are written
        self._known = set()  # those that have had MIN_RUNS runs: they stay when their runs are pruned
        self._other = False
        self._find = functools.lru_cache(maxsize=4096)(self._find)  # hundreds of runs share a name
        self._load(saved)
        for pid in self._rule_names:
            if pid not in self._slots and self._free(self._slots) is not None:
                self._slots[pid] = self._free(self._slots)

    def _load(self, saved):
        """Take over saved slots, except those a rule claims; a broken value is ignored."""
        for pid, v in saved.items() if isinstance(saved, dict) else ():
            slot, seen = (v.get("slot"), v.get("seen")) if isinstance(v, dict) else (None, None)
            if type(slot) is not int or not 0 <= slot < SLOTS or type(seen) not in (int, float):
                continue
            if pid not in self._rule_names and not (seen and _AUTO_ID_RE.fullmatch(pid)):
                continue  # a rule that is gone; its jobs are grouped by their first word now
            if pid in self._fixed or slot in self._slots.values():
                continue
            self._slots[pid], self._seen[pid] = slot, seen
            self._names[pid] = v["name"] if isinstance(v.get("name"), str) else pid
            if not v.get("new"):
                self._known.add(pid)

    @staticmethod
    def _free(slots):
        """The lowest free slot, or None."""
        taken = set(slots.values())
        return next((n for n in range(SLOTS) if n not in taken), None)

    def _match(self, display_name, name):
        """``(project id, first word)`` of a job, whether or not that project is large enough.

        Without a display name the rules go by the job name, but it forms no group. The name made
        up by the platform does not either when it stands in for the display name."""
        return self._find(display_name or name or "", own_name(display_name, name) is None)

    def _find(self, label, unnamed):
        # The longest beginning says most about a name: "eval-math-" has its jobs also below a rule for "eval-".
        # Of two that are the same the first rule has them.
        fits = [(len(p), -i) for i, (_, prefixes) in enumerate(self._rules) for p in prefixes
                if label.lower().startswith(p)]
        if fits:
            return self._rules[-max(fits)[1]][0], None
        word = None if unnamed else first_word(label)
        if word is None:
            return OTHER, None
        pid = word.lower()
        while pid in self._rule_names:  # the prefixes of that rule leave this name out on purpose
            pid += "-auto"
        return pid, word

    def _count(self, runs, now):
        """The runs of each project: ``{project id: _Group}``."""
        found = {}
        for run in runs:
            pid, word = self._match(run.display_name, run.name)
            if pid not in found:
                found[pid] = _Group()
            found[pid].add(run, word, now)
        return found

    def _claimed(self, pid):
        """Whether a rule takes names of this automatic group: all of them or some."""
        return any(pid.startswith(p) or first_word(p) == pid for _, prefixes in self._rules for p in prefixes)

    def _stays(self, pid, group, known):
        """Whether a project keeps the slot it has. ``group``: its runs, or None.

        One that was large once (``known``) does: its runs are pruned one by one, and that must not
        cost it the colour of its past. One that never was gives it back when its runs are over, and
        so does a group whose jobs a rule has taken."""
        if pid in self._rule_names or (group is not None and group.large):
            return True
        return known and (group is not None or not self._claimed(pid))

    def fit(self, runs, now):
        """Learn the automatic groups and the slots.

        ``runs`` are all my runs the database holds, in any order. The runs of a single day are not
        enough: a project that rests for a night would lose its place."""
        found = self._count(runs, now)
        other = found.pop(OTHER, None)
        known = self._known | {pid for pid, g in found.items() if g.runs >= MIN_RUNS}
        seen = {pid: min(t, now) for pid, t in self._seen.items()}
        seen.update((pid, g.seen) for pid, g in found.items())

        slots = {pid: n for pid, n in self._slots.items() if self._stays(pid, found.get(pid), pid in known)}
        automatic = sorted(pid for pid, g in found.items() if g.large and pid not in self._rule_names)
        waiting = [pid for pid in list(self._rule_names) + automatic if pid not in slots]
        waiting.sort(key=lambda pid: -found[pid].runs if pid in found else 0)
        self._share(slots, waiting, seen, now)

        for pid in automatic:
            self._names.setdefault(pid, found[pid].name)
        self._slots, self._known = slots, known & set(slots)
        self._seen = {pid: seen.get(pid, 0) for pid in slots}
        self._names = {pid: name for pid, name in self._names.items() if pid in slots}
        self._other = other is not None or any(pid not in slots for pid in found)

    def _share(self, slots, waiting, seen, now):
        """Give the ``waiting`` projects a slot: the lowest free one, or that of a lesser project.

        A project seen in the last three days keeps its slot; only a rule may take that of an
        automatic group, because somebody asked for that project. Of the others, the one not seen
        for longest goes first, and only for one seen after it: two projects never swap for ever."""
        def rank(pid):
            t = seen.get(pid, 0)
            if pid in self._fixed:
                return (3, 0)
            if t < now - KEEP_SECONDS:
                return (0, t)
            return (2 if pid in self._rule_names else 1, 0)

        for pid in sorted(waiting, key=lambda p: (rank(p)[0], seen.get(p, 0)), reverse=True):
            slot = self._free(slots)
            if slot is None:
                last = min(slots, key=lambda p: (rank(p), seen.get(p, 0), p))
                if rank(pid) <= rank(last):
                    continue
                slot = slots.pop(last)
            slots[pid] = slot

    def of(self, display_name, name=""):
        """The project of a job with this display name (``name``: the job name, for jobs without one)."""
        pid, _ = self._match(display_name, name)
        if pid in self._slots:
            return pid
        self._other = True
        return OTHER

    def projects(self):
        """``[{"id", "name", "slot", "auto"}]`` by slot, ``other`` last and only if it is used.

        Projects without a run at the moment are listed too: they keep their colour, and the
        daily usage of the past months still shows them."""
        out = [{"id": pid, "name": self._rule_names.get(pid) or self._names.get(pid, pid), "slot": slot,
                "auto": pid not in self._rule_names}
               for pid, slot in sorted(self._slots.items(), key=lambda kv: kv[1])]
        if self._other:
            out.append({"id": OTHER, "name": OTHER_NAME, "slot": None, "auto": True})
        return out

    def name_of(self, pid):
        """What a project is called, its id when nobody knows it (any more)."""
        return OTHER_NAME if pid == OTHER else self._rule_names.get(pid) or self._names.get(pid, pid)

    def saved(self):
        """``{id: {"slot", "seen"}}`` to store when it changed.

        With ``name`` where that is not the id, and ``new`` for one that never had MIN_RUNS runs."""
        out = {}
        for pid, slot in self._slots.items():
            out[pid] = {"slot": slot, "seen": self._seen.get(pid, 0)}
            if self._names.get(pid, pid) != pid:
                out[pid]["name"] = self._names[pid]
            if pid not in self._known:
                out[pid]["new"] = True
        return out
