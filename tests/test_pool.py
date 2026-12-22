import copy
import json
import os
import stat
import tempfile
import threading
import unittest
from unittest import mock

from _util import NOW

from scpanel import pool
from scpanel.pool import MAX_AGE, MAX_AHEAD, MAX_FILES, MAX_SIZE, READING, STEPS, Span, history_answer, read_pool
from scpanel.store import Run

POSIX = os.name == "posix"


def node(serving=None, **more):
    """The entry of a node that has served another line."""
    return dict({"slot": "g01", "state": "RUNNING", "serving": serving, "debug": False, "end": None,
                 "end_state": None, "serves": {"line-b": [NOW - 900, NOW - 60]}}, **more)


def status(line, jobs=None, card=None, **more):
    """What the scheduler of ``line`` writes."""
    out = {"at": NOW - 20, "project": line, "template": "2026-12-17a", "workspace": "demo-ws", "jobs": jobs or {}}
    if card is not None:
        out["card"] = card
    return dict(out, **more)


def card(job="pt-card0001", **more):
    return dict({"job": job, "serving": None, "since": NOW - 3600, "slot": "r1", "state": "RUNNING"}, **more)


class PoolCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name

    def path(self, name):
        return os.path.join(self.dir, name)

    def write(self, *files, **named):
        for data in files:
            named[data["project"]] = data
        for line, data in named.items():
            self.raw(line + ".json", json.dumps(data).encode())

    def raw(self, name, data):
        with open(self.path(name), "wb") as f:
            f.write(data)

    def read(self, now=NOW, workspace="demo-ws"):
        return read_pool(self.dir, workspace, now)


class ReadPoolTests(PoolCase):
    def test_example_of_the_format(self):
        self.write({
            "at": 1796679200.1, "project": "line-a", "template": "2026-12-17a", "workspace": "demo-ws",
            "card": {"job": "pt-abc12345", "serving": "line-a", "since": 1796670000.0, "slot": "r1", "state": "RUNNING"},
            "jobs": {"pt-abc12345": {"slot": "r1", "state": "RUNNING", "serving": None, "debug": False, "end": None,
                                     "end_state": None, "serves": {"line-b": [1796671000.0, 1796672000.0]}}}})
        self.assertEqual(self.read(now=1796679210.0), {
            "lines": [{"line": "line-a", "at": 1796679200.1, "template": "2026-12-17a", "lends": 0, "borrows": 0}],
            "jobs": {"pt-abc12345": {"owner": "line-a", "serving": None, "since": None, "slot": "r1"}},
            "standard": {"job": "pt-abc12345", "owner": "line-a", "serving": None, "since": 1796672000.0}})

    def test_who_lends_to_whom(self):
        self.write(
            status("line-b", {"pt-b1": node("line-a", slot="d1", debug=True)}),
            status("line-a", {"pt-a1": node("line-b"), "pt-a2": node("line-c", slot="g02"), "pt-a3": node(None)},
                   card("pt-a9", serving="line-b")))
        got = self.read()
        self.assertEqual([(x["line"], x["lends"], x["borrows"]) for x in got["lines"]],
                         [("line-a", 3, 1), ("line-b", 1, 2)])
        self.assertEqual(got["jobs"], {
            "pt-a1": {"owner": "line-a", "serving": "line-b", "since": NOW - 900, "slot": "g01"},
            # line-c has no file, and since when it is served was not written down.
            "pt-a2": {"owner": "line-a", "serving": "line-c", "since": None, "slot": "g02"},
            "pt-a3": {"owner": "line-a", "serving": None, "since": None, "slot": "g01"},
            "pt-a9": {"owner": "line-a", "serving": "line-b", "since": None, "slot": "r1"},
            "pt-b1": {"owner": "line-b", "serving": "line-a", "since": None, "slot": "d1"}})
        self.assertEqual(got["standard"], {"job": "pt-a9", "owner": "line-a", "serving": "line-b", "since": None})
        json.dumps(got, allow_nan=False)

    def test_since_when_it_is_lent(self):
        def since(serving="line-b", **more):
            self.write(status("line-a", {"pt-1": node(serving, **more)}))
            return self.read()["jobs"]["pt-1"]["since"]

        self.assertEqual(since(), NOW - 900)
        self.assertEqual(since(serves={"line-c": [NOW - 9000, NOW - 8000], "line-b": [NOW - 500, NOW]}), NOW - 500)
        self.assertEqual(since(serves={"line-b": [int(NOW) - 5]}), NOW - 5)
        # Back at line-b after a turn at line-c. The file has only the first time of each.
        self.assertEqual(since(serves={"line-c": [NOW - 700, NOW - 300], "line-b": [NOW - 900, NOW]}), NOW - 300)
        self.assertEqual(since(serves={"line-c": ["x", None], "line-d": 5, "line-e": [], "line-b": [NOW - 900, NOW]}),
                         NOW - 900)
        # The home of the node is no line that it is lent to, whatever the file says.
        for home in (None, "line-a"):
            self.assertIsNone(since(home, serves={"line-a": [NOW - 900, NOW]}))
        # The file can have been written while this round was on its way, but not by a clock that is right long after.
        self.assertEqual(since(serves={"line-b": [NOW + 60, NOW + 60]}), NOW)
        self.assertIsNone(since(serves={"line-b": [NOW + MAX_AHEAD + 1, NOW]}))
        for odd in (None, 5, "x", [], [["line-b", NOW - 900]], {}, {"line-c": [NOW - 900, NOW]}, {"line-b": None},
                    {"line-b": NOW - 900}, {"line-b": {"0": NOW - 900}}, {"line-b": []}, {"line-b": [None, NOW]},
                    {"line-b": ["1", NOW]}, {"line-b": [True, NOW]}, {"line-b": [0, NOW]}, {"line-b": [-5, NOW]},
                    {"line-b": [[NOW - 900], NOW]}, {"line-b": [float("nan"), NOW]}, {"line-b": [float("inf"), NOW]}):
            self.assertIsNone(since(serves=odd), odd)

    def test_nothing_to_say(self):
        self.assertIsNone(self.read())  # no files
        self.assertIsNone(read_pool(self.path("nope"), "demo-ws", NOW))
        self.raw("file", b"x")
        self.assertIsNone(read_pool(self.path("file"), "demo-ws", NOW))
        self.assertIsNone(read_pool("no\0name", "demo-ws", NOW))
        self.write(status("line-a", at=NOW - MAX_AGE - 1), status("line-b", workspace="demo-ws-2"))
        self.assertIsNone(self.read())

    def test_only_nodes_that_run(self):
        self.write(status("line-a", {
            "pt-1": node("line-b"), "pt-2": node("line-b", state="SUCCEEDED"), "pt-3": node("line-b", state="?"),
            "pt-4": node("line-b", end=NOW - 5), "pt-5": node("line-b", state="QUEUED")}))
        got = self.read()
        self.assertEqual(list(got["jobs"]), ["pt-1"])
        self.assertEqual(got["lines"][0]["lends"], 1)

    def test_another_workspace(self):
        self.write(status("line-a"), status("line-b", workspace="demo-ws-2"), status("line-c", workspace=None))
        with open(self.path("line-d.json"), "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in status("line-d").items() if k != "workspace"}, f)
        self.assertEqual([x["line"] for x in self.read()["lines"]], ["line-a"])
        for workspace in ("", None):
            self.assertIsNone(self.read(workspace=workspace))

    def test_age(self):
        for at, fresh in ((NOW, True), (NOW - MAX_AGE, True), (NOW - MAX_AGE - 1, False), (NOW + MAX_AHEAD, True),
                          (NOW + MAX_AHEAD + 1, False), (int(NOW), True)):
            self.write(status("line-a", at=at))
            self.assertEqual(self.read() is not None, fresh, at - NOW)

    def test_usual_folder(self):
        folder = self.path(os.path.join(".sensecore_locks", "relay"))
        os.makedirs(folder)
        with open(os.path.join(folder, "line-a.json"), "w", encoding="utf-8") as f:
            json.dump(status("line-a"), f)
        with mock.patch.dict(os.environ, {"HOME": self.dir, "USERPROFILE": self.dir}):
            for directory in ("", None, "~/.sensecore_locks/relay"):
                self.assertEqual(len(read_pool(directory, "demo-ws", NOW)["lines"]), 1)


class CardTests(PoolCase):
    def standard(self, *files):
        self.write(*files)
        got = self.read()
        return got["standard"], got["jobs"]

    def test_only_a_running_one(self):
        for state in (None, "SUBMITTING", "QUEUED", "SUCCEEDED", "running", 1):
            self.assertEqual(self.standard(status("line-a", card=card(state=state))), (None, {}))
        self.assertEqual(self.standard(status("line-a")), (None, {}))

    def test_whom_it_serves(self):
        for own_word, entry, wanted in (
                ("line-b", None, "line-b"), ("line-a", None, None), (None, None, None),
                (None, "line-b", "line-b"),  # the card does not know: the entry of the node counts
                ("line-c", "line-b", "line-c"), ("line-a", "line-b", None)):
            jobs = {"pt-card0001": node(entry, slot="r1")}
            standard, nodes = self.standard(status("line-a", jobs, card(serving=own_word)))
            since = {"line-b": NOW - 900, "line-c": None, None: NOW - 60}[wanted]
            self.assertEqual(standard, {"job": "pt-card0001", "owner": "line-a", "serving": wanted, "since": since})
            self.assertEqual(nodes, {"pt-card0001": {
                "owner": "line-a", "serving": wanted, "since": since if wanted else None, "slot": "r1"}})

    def test_since_when_the_line_that_uses_it_has_it(self):
        """The card's own time is that of the submission. Who got the card when stands in the entry of the node."""
        def since(serving, **serves):
            jobs = {"pt-card0001": node(serving, serves={"line-" + x: t for x, t in serves.items()})} if serves else {}
            return self.standard(status("line-a", jobs, card(serving=serving or "line-a")))[0]["since"]

        self.assertIsNone(since(None))  # it never worked for another line: since the job began
        self.assertEqual(since("line-b", b=[NOW - 900, NOW]), NOW - 900)
        self.assertEqual(since(None, b=[NOW - 900, NOW - 500]), NOW - 500)
        self.assertEqual(since(None, b=[NOW - 900, NOW - 500], c=[NOW - 400, NOW - 300]), NOW - 300)
        self.assertEqual(since("line-c", b=[NOW - 900, NOW - 500], c=[NOW - 400, NOW]), NOW - 400)
        self.assertEqual(since("line-c", b=[NOW - 900, NOW - 500], c=[NOW - 1400, NOW]), NOW - 500)
        self.assertIsNone(since("line-c", b=[NOW - 900, NOW - 500]))
        self.assertIsNone(since(None, a=[NOW - 900, NOW]))  # its own line is none of the others
        for odd in ([None, None], [NOW, NOW + MAX_AHEAD + 1], [0], [[]], ["x"], [True]):
            self.assertIsNone(since(None, b=odd), odd)

    def test_what_was_noted_corrects_the_files(self):
        """They have the first visit to a line, not the one that goes on now."""
        jobs = {"pt-card0001": node("line-b"), "pt-2": node("line-b"), "pt-3": node(None), "pt-4": node("line-c"),
                "pt-5": node("line-b")}
        begun = {("pt-card0001", "line-b"): NOW - 100, ("pt-2", "line-b"): NOW - 5000, ("pt-3", "line-b"): NOW - 5,
                 ("pt-4", "line-c"): NOW - 5, ("pt-5", "line-c"): NOW - 5, READING[1:]: NOW}
        self.write(status("line-a", jobs, card(serving="line-b")))
        block = self.read()
        pool.tell_since(block, begun)
        self.assertEqual({name: j["since"] for name, j in block["jobs"].items()}, {
            "pt-card0001": NOW - 100, "pt-2": NOW - 900, "pt-3": None, "pt-4": None, "pt-5": NOW - 900})
        self.assertEqual(block["standard"]["since"], NOW - 100)
        self.write(status("line-a", jobs, card(serving="line-a")))
        block = self.read()
        pool.tell_since(block, begun)
        self.assertEqual(block["standard"]["since"], NOW - 60)  # back at its own line
        pool.tell_since(None, begun)

    def test_not_among_the_jobs(self):
        # The list has only nodes that have served another line.
        self.assertEqual(self.standard(status("line-a", card=card()))[1], {})
        self.assertEqual(self.standard(status("line-a", card=card(serving="line-b")))[1],
                         {"pt-card0001": {"owner": "line-a", "serving": "line-b", "since": None, "slot": "r1"}})

    def test_the_one_seen_last_counts(self):
        # Each scheduler keeps a record, and one of them has not noticed the end of its job yet.
        old, new = card("pt-old", at=NOW - 500), card("pt-new", at=NOW - 30)
        for a, b in ((old, new), (new, old)):
            standard, _ = self.standard(status("line-a", card=a), status("line-b", card=b))
            self.assertEqual(standard["job"], "pt-new")
        # Without the time of the look, that of the file.
        standard, _ = self.standard(status("line-a", card=card("pt-1"), at=NOW - 10),
                                    status("line-b", card=card("pt-2"), at=NOW - 50))
        self.assertEqual(standard["job"], "pt-1")

    def test_a_look_in_the_future_hides_no_other(self):
        """A clock that was wrong for a while leaves such a time behind, and the file says it again and again."""
        for ahead in (60, MAX_AHEAD + 60, 30 * 86400):
            for a, b in (("line-a", "line-b"), ("line-b", "line-a")):
                standard, _ = self.standard(status(a, card=card("pt-old", at=NOW + ahead), at=NOW - 200),
                                            status(b, card=card("pt-new", at=NOW - 30), at=NOW - 20))
                self.assertEqual(standard["job"], "pt-new", (ahead, a))
        self.assertEqual(self.standard(status("line-a", card=card("pt-old", at=NOW + 9e5)),
                                       status("line-b"))[0]["job"], "pt-old")  # the only one still counts

    def test_odd_records(self):
        for odd in ("x", 1, [], [card()], card(job=None), card(job=5), card(job="../x"), card(job="")):
            self.assertEqual(self.standard(status("line-a", card=odd)), (None, {}))
        for since in (None, "yesterday", True, -1, 1e999):
            self.assertIsNone(self.standard(status("line-a", card=card(since=since)))[0]["since"])
        for entry in (None, 5, [], {}, node(serves=None), node(serves=[1]), node(serves={"line-b": 5})):
            self.assertIsNone(self.standard(status("line-a", {"pt-card0001": entry}, card()))[0]["since"])


class HostileFileTests(PoolCase):
    """Files that are not what they should be are left out; the others count."""

    def setUp(self):
        PoolCase.setUp(self)
        self.write(status("line-a", {"pt-1": node("line-b")}))
        self.good = self.read()
        self.assertEqual(len(self.good["lines"]), 1)

    def test_names(self):
        for name in (".line-b.json", ".line-b.json.tmp-123", "line-b.json.tmp", "line-b.JSON", "line b.json", "línea.json",
                     "x" * 65 + ".json", ".json", "line-b", "line-b.txt"):
            self.raw(name, json.dumps(status(name.split(".json")[0])).encode())
        self.assertEqual(self.read(), self.good)
        self.write(status("x" * 64))
        self.assertEqual(len(self.read()["lines"]), 2)

    def test_a_file_that_belongs_to_another_line(self):
        for project in ("line-a", "line-c", "", None, 5):
            self.write(**{"line-b": status("line-b", project=project)})
            self.assertEqual(self.read(), self.good)

    def test_content(self):
        whole = json.dumps(status("line-b")).encode()
        for data in (b"", b"{", whole[:-1], whole[:40], b"null", b"[]", b"5", b'"x"', b"[" + whole + b"]", b"\xff\xfe" + whole,
                     whole.decode().encode("utf-16"), b"[" * 100000, b'{"a":' * 100000, b'{"at": ' + b"9" * 500000 + b"}",
                     whole.replace(b'"at": ', b'"at": 1' + b"0" * 5000), whole + whole, b"\0" * 1000):
            self.raw("line-b.json", data)
            self.assertEqual(self.read(), self.good, data[:60])

    def test_times(self):
        for at in (None, "", str(NOW), True, [NOW], {}, 0, -5, float("nan"), float("inf"), 10 ** 19):
            self.write(status("line-b", at=at))
            self.assertEqual(self.read(), self.good, at)

    def test_values_of_a_wrong_kind(self):
        for jobs in (None, [], "x", 5, {"": node()}, {"a b": node()}, {"../x": node()}, {"x" * 200: node()},
                     {"pt-2": None}, {"pt-2": []}, {"pt-2": "RUNNING"}, {"pt-2": {}}, {"pt-2": node(state=["RUNNING"])}):
            self.write(dict(status("line-b"), jobs=jobs))
            got = self.read()
            self.assertEqual((len(got["lines"]), got["jobs"]), (2, self.good["jobs"]), jobs)
        for odd in (5, [], {}, "", "a b", "<b>", "../x", "x" * 65, "line-b", True):
            self.write(status("line-b", {"pt-2": node(odd, slot=odd)}, template=odd))
            got = self.read()
            self.assertIsNone(got["jobs"]["pt-2"]["serving"], odd)
            for value in (got["jobs"]["pt-2"]["slot"], got["lines"][1]["template"]):
                self.assertIn(value, (None, "line-b"))

    def test_two_claim_one_node(self):
        self.write(status("line-c", {"pt-1": node("line-a")}, at=NOW - 5))
        self.assertEqual(self.read()["jobs"]["pt-1"]["owner"], "line-c")  # the newest word counts
        self.write(status("line-c", {"pt-1": node("line-a")}, at=NOW - 500))
        got = self.read()
        self.assertEqual(got["jobs"]["pt-1"]["owner"], "line-a")
        self.assertEqual([x["lends"] for x in got["lines"]], [1, 0])

    def test_size(self):
        self.write(status("line-b", note="x" * MAX_SIZE))
        self.assertEqual(self.read(), self.good)
        data = json.dumps(status("line-b")).encode()
        self.raw("line-b.json", data + b" " * (MAX_SIZE - len(data)))
        self.assertEqual(len(self.read()["lines"]), 2)
        self.raw("line-b.json", data + b" " * (MAX_SIZE - len(data) + 1))
        self.assertEqual(self.read(), self.good)

    def test_number_of_files(self):
        self.write(*[status("line-%03d" % i) for i in range(MAX_FILES + 5)])
        self.assertEqual(len(self.read()["lines"]), MAX_FILES)

    def test_folder_with_the_name_of_a_file(self):
        os.mkdir(self.path("line-b.json"))
        self.assertEqual(self.read(), self.good)

    def test_file_that_is_gone(self):
        with mock.patch("os.listdir", return_value=["line-a.json", "line-b.json"]):
            self.assertEqual(self.read(), self.good)

    @unittest.skipUnless(POSIX, "needs POSIX files")
    def test_no_links_and_no_pipes(self):
        self.write(**{"elsewhere": status("line-b")})
        os.rename(self.path("elsewhere.json"), self.path("elsewhere"))
        os.symlink(self.path("elsewhere"), self.path("line-b.json"))
        self.assertEqual(self.read(), self.good)
        with mock.patch("os.path.islink", return_value=False):  # swapped for a link after the check
            self.assertEqual(self.read(), self.good)
        with mock.patch.object(pool, "_FLAGS", os.O_RDONLY):  # as on Windows
            self.assertEqual(self.read(), self.good)
        os.unlink(self.path("line-b.json"))
        os.mkfifo(self.path("line-b.json"))  # to open it would wait for ever
        self.assertEqual(self.read(), self.good)

    @unittest.skipUnless(POSIX, "needs POSIX files")
    def test_only_files_of_this_user(self):
        with mock.patch("os.getuid", return_value=os.getuid() + 1):
            self.assertIsNone(self.read())
        with mock.patch("os.getuid", return_value=os.stat(os.devnull).st_uid):  # mine, but no file
            self.assertRaises(OSError, pool._read_file, os.devnull)

    def test_every_file_is_closed(self):
        self.write(status("line-b", note="x" * MAX_SIZE))
        with mock.patch("os.open", wraps=os.open) as opened, mock.patch("os.close", wraps=os.close) as closed:
            self.read()
        self.assertEqual((opened.call_count, closed.call_count), (2, 2))

    @unittest.skipUnless(POSIX and os.getuid(), "needs file modes")
    def test_file_that_cannot_be_read(self):
        self.write(status("line-b"))
        os.chmod(self.path("line-b.json"), 0)
        self.assertEqual(self.read(), self.good)


class LiveFileTests(PoolCase):
    def test_half_written(self):
        """A file that makes no sense is read once more."""
        whole = json.dumps(status("line-a")).encode()
        for answers, wanted in (([whole[:50], whole], 1), ([b"", whole], 1), ([whole[:50], whole[:50], whole], None)):
            with mock.patch.object(pool, "_read_file", side_effect=answers), \
                    mock.patch("os.listdir", return_value=["line-a.json"]):
                got = self.read()
            self.assertEqual(got and len(got["lines"]), wanted)

    def test_replaced_all_the_time(self):
        """The way the schedulers write: into a temporary file that then takes the place."""
        versions = [status("line-a", {"pt-%d" % n: node("line-b") for n in range(k)}) for k in (1, 300)]
        self.write(versions[0])
        stop = threading.Event()

        def writer():
            tmp, i = self.path(".line-a.json.tmp-1"), 0
            while not stop.is_set():
                i += 1
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(versions[i % 2], f)
                try:
                    os.replace(tmp, self.path("line-a.json"))
                except PermissionError:  # Windows: not while it is being read
                    continue

        t = threading.Thread(target=writer)
        t.start()
        try:
            got = [self.read() for _ in range(100)]
        finally:
            stop.set()
            t.join()
        if POSIX:  # nor can it be opened there at the moment it is replaced
            self.assertNotIn(None, got)
        self.assertLessEqual({g["lines"][0]["lends"] for g in got if g}, {1, 300})

    def test_nothing_is_changed(self):
        self.write(status("line-a", {"pt-1": node("line-b")}, card()))
        path = self.path("line-a.json")
        with open(path, "rb") as f:
            content = f.read()
        before = os.stat(path)
        if POSIX:
            os.chmod(path, stat.S_IRUSR)
            os.chmod(self.dir, stat.S_IRUSR | stat.S_IXUSR)
            self.addCleanup(os.chmod, self.dir, stat.S_IRWXU)
        first = self.read()
        self.assertEqual(self.read(), first)
        self.assertEqual(os.listdir(self.dir), ["line-a.json"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), content)
        self.assertEqual(os.stat(path).st_mtime_ns, before.st_mtime_ns)

    def test_the_result_is_its_own(self):
        self.write(status("line-a", {"pt-1": node("line-b")}, card("pt-1")))
        got = self.read()
        want = copy.deepcopy(got)
        got["jobs"]["pt-1"]["owner"] = got["standard"]["owner"] = "x"
        self.assertEqual(self.read(), want)


class LineProjectTests(PoolCase):
    """Which project a line works on. The files say only what the line is called."""

    def lines(self, jobs, projects=("agent", "rm", "eval"), before=None):
        jobs = [{"name": name, "display_name": label, "project": project} for name, label, project in jobs]
        return pool.line_projects(self.read(), jobs, set(projects), before)

    def test_by_the_nodes_it_names(self):
        self.write(status("line-a", {"pt-1": node(), "pt-2": node(), "pt-3": node("line-b")}), status("line-b"))
        jobs = [("pt-1", "agent-1", "agent"), ("pt-2", "rm-7", "rm"), ("pt-3", "agent-2", "agent")]
        # Most of the nodes of line-a are in Agent RL, lent or not. Nothing is known about line-b.
        self.assertEqual(self.lines(jobs), {"line-a": "agent", "line-b": None})
        # A node that is not running any more, or not mine, has no say.
        self.assertEqual(self.lines(jobs[1:2]), {"line-a": "rm", "line-b": None})
        self.assertEqual(self.lines([]), {"line-a": None, "line-b": None})

    def test_by_the_names_of_the_jobs(self):
        self.write(status("line-a", {"pt-9": node()}), status("line"))
        jobs = [("pt-1", "Line-A-07", "rm"), ("pt-2", "line-a", "rm"), ("pt-3", "lineup-1", "eval"),
                ("pt-4", "line_4", "agent"), ("pt-5", "", None), ("line-a.6", "", "rm")]
        # "line-a-07" begins with "line" as well, but the longer id fits it better.
        self.assertEqual(self.lines(jobs), {"line-a": "rm", "line": "agent"})
        self.assertEqual(self.lines(jobs[4:]), {"line-a": "rm", "line": None})
        # The file of line-a says whose node this is, whatever it is called.
        self.assertEqual(self.lines([("pt-9", "line-7", "eval")]), {"line-a": "eval", "line": None})

    def test_a_line_that_is_only_served(self):
        self.write(status("line-a", {"pt-1": node("Agent"), "pt-2": node("line-c")}))
        self.assertEqual(self.lines([("pt-1", "x-1", "rm"), ("pt-2", "x-2", "rm")]),
                         {"line-a": "rm", "Agent": "agent", "line-c": None})

    def test_what_was_known_before(self):
        self.write(status("line-a"), status("rm"), status("line-c"))
        before = {"line-a": "eval", "rm": "eval", "line-c": "gone", "line-d": "eval"}
        self.assertEqual(self.lines([], before=before), {"line-a": "eval", "rm": "rm", "line-c": None})
        # A job says more.
        self.assertEqual(self.lines([("pt-1", "line-a-1", "agent")], before=before)["line-a"], "agent")

    def test_jobs_without_a_group(self):
        # "other" is not among the projects: it holds what belongs to none.
        self.write(status("line-a", {"pt-1": node()}))
        self.assertEqual(self.lines([("pt-1", "一次性", "other")]), {"line-a": None})


class HistoryAnswerTests(unittest.TestCase):
    """What the spans in the store add up to. How they get there is in test_store."""

    HOME = {"line-a": "agent", "line-b": "rm", "line-c": None, "line-e": "agent"}

    def setUp(self):
        self.runs = [self.run_("pt-1"), self.run_("pt-2", gpus=8)]
        self.spans = [self.span(READING, -600, 0, 1)]

    @staticmethod
    def run_(name, started=-600, ended=None, gpus=1):
        """A run of mine, its times in minutes from NOW."""
        return Run(name + ":u", name, "u", name, "me", "c", "c", "SPOT", gpus, 0, 1, NOW, NOW + started * 60,
                   None if ended is None else NOW + ended * 60, "running")

    @staticmethod
    def span(key, first, last, open_=0):
        return Span(0, *key, NOW + first * 60, NOW + last * 60, open_)

    def answer(self, *spans, hours=24, start=-600):
        return history_answer(self.spans + list(spans), NOW + start * 60 if start is not None else None, self.runs,
                              self.HOME, NOW, hours)

    def hours(self, *spans, **kw):
        return {(p["from"], p["to"]): p["gpu_hours"] for p in self.answer(*spans, **kw)["pairs"]}

    def test_hours_and_course(self):
        got = self.answer(self.span(("pt-1", "line-a", "line-b"), -120, -60), self.span(("pt-2", "line-a", "line-b"), -90, -45))
        self.assertEqual({k: v for k, v in got.items() if k != "pairs"}, {
            "now": NOW, "hours": 24, "coverage_from": NOW - 36000, "from": NOW - 86400, "step": 1800.0})
        (pair,) = got["pairs"]
        self.assertEqual((pair["from"], pair["to"], pair["gpu_hours"]), ("agent", "rm", 7.0))
        # Half hours: nobody looked before the panel was started, then nothing was lent, then 1, 9, 4 and 0 cards.
        self.assertEqual(pair["course"], [None] * 28 + [0.0] * 16 + [1.0, 9.0, 4.0, 0.0])
        self.assertEqual(sum(filter(None, pair["course"])) * got["step"] / 3600, pair["gpu_hours"])
        json.dumps(got, allow_nan=False)

    def test_pairs(self):
        spans = [self.span(("pt-1", "line-a", "line-b"), -60, 0), self.span(("pt-1", "line-b", "line-a"), -120, -60),
                 self.span(("pt-2", "line-a", "line-c"), -60, 0), self.span(("pt-2", "line-d", "line-c"), -120, -90)]
        got = self.answer(*spans)["pairs"]
        # A line without a project goes by its own name, and the one that lent most comes first.
        self.assertEqual([(p["from"], p["to"], p["gpu_hours"]) for p in got],
                         [("agent", "line-c", 8.0), ("line-d", "line-c", 4.0), ("agent", "rm", 1.0), ("rm", "agent", 1.0)])
        # Two lines of one project lend each other nothing.
        self.assertEqual(self.hours(self.span(("pt-1", "line-a", "line-e"), -60, 0)), {})

    def test_what_goes_on(self):
        key = ("pt-1", "line-a", "line-b")
        self.assertEqual(self.hours(self.span(key, -60, -5, 1)), {("agent", "rm"): 1.0})  # the time is written now and then
        self.assertEqual(self.hours(self.span(key, -60, -31, 1)), {("agent", "rm"): 0.48})  # the panel was closed then
        self.assertEqual(self.hours(self.span(key, -60, -5, 0)), {("agent", "rm"): 0.92})

    def test_only_while_the_run_was_there(self):
        self.runs = [self.run_("pt-1", -90, -60), self.run_("pt-1", -30), self.run_("pt-3")._replace(started=None),
                     self.run_("pt-4", gpus=0)]
        keys = [(name, "line-a", "line-b") for name in ("pt-1", "pt-2", "pt-3", "pt-4")]
        self.assertEqual(self.hours(*(self.span(key, -120, 0, 1) for key in keys)), {("agent", "rm"): 1.0})

    def test_only_what_was_recorded(self):
        key = ("pt-1", "line-a", "line-b")
        # The file can say that a node was lent before anything was written down.
        self.assertEqual(self.hours(self.span(key, -700, -540)), {("agent", "rm"): 1.0})
        self.assertEqual(self.hours(self.span(key, -60, 0), hours=1), {("agent", "rm"): 1.0})
        self.assertEqual(self.hours(self.span(key, -240, 0), hours=1), {("agent", "rm"): 1.0})
        self.assertEqual(self.answer(self.span(key, -60, 0), start=None)["pairs"], [])
        # Nobody looked for some hours, and the card was lent before and after them.
        self.spans = [self.span(READING, -600, -480), self.span(READING, -120, 0, 1)]
        (pair,) = self.answer(self.span(key, -510, -420), self.span(key, -60, 0))["pairs"]
        self.assertEqual(pair["course"], [None] * 28 + [0.0] * 3 + [1.0, 1.0, 1.0] + [None] * 10 + [0.0] * 2 + [1.0] * 2)

    def test_steps(self):
        for hours in (1, 7, 24, 336):
            got = self.answer(self.span(("pt-1", "line-a", "line-b"), -60, 0), hours=hours)
            self.assertEqual((len(got["pairs"][0]["course"]), got["step"]), (STEPS, hours * 3600 / STEPS))
            self.assertAlmostEqual(sum(filter(None, got["pairs"][0]["course"])) * got["step"] / 3600, 1, delta=0.05)


if __name__ == "__main__":
    unittest.main()
