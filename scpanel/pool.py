"""Reader for the status files of schedulers that share their nodes.

Some people run several schedulers on one computer, one for each line of work, which lend each
other their GPU nodes. Each of them writes ``<line>.json`` with what its nodes do at the moment.
The panel only reads these files, and never locks one. They belong to other programs, so a file
can be replaced or half written while it is read, and whatever does not look right is left out.

A file tells about now only. Who lent what over the last days is in the store, where every round
of the collector adds to it (Store.note_lending).
"""

import json
import math
import os
import re
import stat
from collections import namedtuple

DEFAULT_DIR = os.path.join("~", ".sensecore_locks", "relay")
MAX_AGE = 1800.0  # seconds after which a file says nothing about now
MAX_AHEAD = 300.0  # seconds: what lies further in the future was not written by a clock that is right
MAX_SIZE = 1 << 20
MAX_FILES = 64

STEPS = 48  # in the course of what was lent: half hours when a day is asked for
NOTED_EVERY = 300.0  # seconds after which the spans that go on are given the time again

# A stretch of time in which the node ``job``, submitted by the line ``owner``, worked for another ``line``.
# While it is ``open`` its ``last`` is as old as NOTED_EVERY allows.
Span = namedtuple("Span", "id job owner line first last open")
# The names of the span that tells since when there are files to read. No job and no line is called that.
READING = ("", "", "")

# The id of a line, which is also the name of its file. One that begins with a dot is none: that is
# how temporary files are called.
_LINE_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}")
_JOB_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)


def _name(value, pattern=_LINE_RE):
    """``value`` if it is a name, else None."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _time(value):
    """``value`` as a time in seconds, None if it is none."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def _read_file(path):
    """The bytes of a small regular file of this user; OSError for anything else. What counts is
    the file that was opened, and opening a pipe must not wait for its other end."""
    if os.path.islink(path):  # Windows has no O_NOFOLLOW
        raise OSError("a link")
    fd = os.open(path, _FLAGS)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (hasattr(os, "getuid") and st.st_uid != os.getuid()):
            raise OSError("not a file of this user")
        data = b""
        while len(data) <= MAX_SIZE:
            part = os.read(fd, MAX_SIZE + 1 - len(data))
            if not part:
                return data
            data += part
        raise OSError("too large")
    finally:
        os.close(fd)


def _integer(text):
    if len(text) > 20:  # the time that int() needs grows with the square of the length
        raise ValueError("a number that long is none")
    return int(text)


def _parse(data):
    """The JSON object in ``data``, or None."""
    try:
        value = json.loads(data.decode("utf-8"), parse_int=_integer)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _read_json(path):
    """The JSON object in a file, or None. Read a second time when it makes no sense: it may just
    have been written."""
    for _ in range(2):
        try:
            value = _parse(_read_file(path))
        except OSError:
            return None
        if value is not None:
            return value
    return None


def _current(directory, workspace, now):
    """[(line, time, content)] of the files that say something about ``workspace`` now, by name."""
    try:
        names = sorted(os.listdir(directory))
    except (OSError, ValueError):
        return []
    lines = [n[:-len(".json")] for n in names if n.endswith(".json") and _name(n[:-len(".json")])]
    out = []
    for line in lines[:MAX_FILES]:
        data = _read_json(os.path.join(directory, line + ".json")) or {}
        at = _time(data.get("at"))
        if (at is not None and -MAX_AHEAD <= now - at <= MAX_AGE
                and data.get("project") == line and data.get("workspace") == workspace):
            out.append((line, at, data))
    return out


def _serving(line, value):
    """The other line that a node of ``line`` works for, None while it does its own line's work."""
    return _name(value) if value != line else None


def _past(value, now):
    """``value`` as a time that is over. The clock that wrote it may be ahead a little."""
    t = _time(value)
    return min(t, now) if t is not None and t <= now + MAX_AHEAD else None


def _since(line, entry, serving, now):
    """Since when a node of ``line`` works for ``serving``, or for its own line when that is None. Its entry tells of
    the others, ``"serves": {line: [first, last]}``: when it was first seen to work for each of them, and when it was
    last. A line that got it back after another one has it since the last time of that one. None when nothing tells."""
    serves = entry.get("serves") if isinstance(entry.get("serves"), dict) else {}
    seen = {x: times for x, times in serves.items() if times and isinstance(times, list)}
    first = _past(seen[serving][0], now) if serving in seen else None
    if serving and first is None:
        return None
    before = [_past(times[-1], now) for x, times in seen.items() if x not in (line, serving)]
    return max([t for t in [first] + before if t is not None], default=None)


def _node(line, entry, serving, now):
    return {"owner": line, "serving": serving, "since": _since(line, entry, serving, now) if serving else None,
            "slot": _name(entry.get("slot"))}


def _nodes(line, data, now):
    """{job: {"owner", "serving", "since", "slot"}} of the running nodes in the content of a file."""
    jobs = data.get("jobs")
    return {job: _node(line, j, _serving(line, j.get("serving")), now)
            for job, j in (jobs.items() if isinstance(jobs, dict) else ())
            if _name(job, _JOB_RE) and isinstance(j, dict) and j.get("state") == "RUNNING" and j.get("end") is None}


def _card(line, data, nodes, now):
    """(job, node, since) for the standard card if ``line`` has it running, else None. ``since`` is about the line
    that uses it now, also when that is its own: None then means that it has done so from the start."""
    card = data.get("card")
    if not isinstance(card, dict) or card.get("state") != "RUNNING" or not _name(card.get("job"), _JOB_RE):
        return None
    job = card["job"]
    entry = data["jobs"][job] if job in nodes else {}
    # The card's own record can leave open whom it serves; then the entry of the node counts. Since when it
    # serves them only the entry tells: the time in the record is that of the submission.
    if job in nodes and not isinstance(card.get("serving"), str):
        node = nodes[job]
    else:
        node = _node(line, dict(entry, slot=card.get("slot")), _serving(line, card.get("serving")), now)
    return job, node, _since(line, entry, node["serving"], now)


def read_pool(directory, workspace, now):
    """Who lends nodes to whom at ``now``, or None when no scheduler says anything about it::

        {"lines": [{"line", "at", "template", "lends", "borrows"}],
         "jobs": {job: {"owner", "serving", "since", "slot"}},
         "standard": {"job", "owner", "serving", "since"} or None}

    ``directory`` may be empty for the usual one. ``serving`` is None while a node does the work
    of its own line, and so is ``since``, which else says when it began to work for the other one.
    That of ``standard`` is when the line that uses the card now got it, its own or another one, and
    None when it has had it since the job began or nobody knows. ``lends`` and ``borrows`` count
    nodes. A line can be served that has no file.
    """
    files = _current(os.path.expanduser(directory or DEFAULT_DIR), workspace, now) if workspace else []
    if not files:
        return None
    jobs, cards = {}, []
    for line, at, data in sorted(files, key=lambda f: f[1]):  # the newest word on a job counts
        nodes = _nodes(line, data, now)
        card = _card(line, data, nodes, now)
        if card:
            job, node, since = card
            # A file cannot tell of a look at the card that came after it. One whose clock was ahead would win.
            cards.append((min(_past(data["card"].get("at"), now) or at, at),
                          {"job": job, "owner": line, "serving": node["serving"], "since": since}))
            if node["serving"] or job in nodes:
                nodes[job] = node
        jobs.update(nodes)
    card = max(cards, key=lambda c: c[0])[1] if cards else None  # there is one card: the last one seen
    return {
        "lines": [{"line": line, "at": at, "template": _name(data.get("template")),
                   "lends": sum(1 for j in jobs.values() if j["owner"] == line and j["serving"]),
                   "borrows": sum(1 for j in jobs.values() if j["serving"] == line)} for line, at, data in files],
        "jobs": jobs,
        "standard": card,
    }


def _named_after(label, line):
    """Whether the display name of a job begins with the id of a line: "line-a-07" does with "line-a"."""
    label, line = label.lower(), line.lower()
    return label.startswith(line) and label[len(line):len(line) + 1] in ("", "-", "_", ".")


def line_projects(pool, jobs, projects, before=None):
    """Which project each line works on: ``{line: project id or None}``, for the lines that are served as well.

    ``jobs`` are my running jobs with their ``project``, and ``projects`` the ids there are. A line and a
    project belong together when most of the jobs that the line's file names, or whose display name
    begins with the line's id, are in that project. A line without such a job is the project of the
    same name, or stays what it was ``before``: a line is not always at work on a node of its own."""
    lines = {row["line"] for row in pool["lines"]} | {j["serving"] for j in pool["jobs"].values() if j["serving"]}
    votes = {line: {} for line in lines}
    for job in jobs:
        if job.get("project") not in projects:
            continue
        line, label = pool["jobs"].get(job["name"], {}).get("owner"), job.get("display_name") or job["name"]
        if line is None:  # the longest id that fits: "line-a-07" is a job of "line-a", not of "line"
            line = max((x for x in lines if _named_after(label, x)), key=len, default=None)
        if line is not None:
            votes[line][job["project"]] = votes[line].get(job["project"], 0) + 1
    out = {}
    for line, some in votes.items():
        known = [max(sorted(some), key=some.get)] if some else [line.lower(), (before or {}).get(line)]
        out[line] = next((p for p in known if p in projects), None)
    return out


# ---------------------------------------------------------------- who lent what, over time


def lent_now(pool):
    """``{(job, owner, line): since}`` of the nodes in the block of read_pool that work for another line. READING
    is among them when there is a block: without one nobody knows whether something is lent."""
    out = {}
    if pool is not None:
        out[READING] = None
        for job, j in pool["jobs"].items():
            if j["serving"]:
                out[job, j["owner"], j["serving"]] = j["since"]
    return out


def tell_since(pool, begun):
    """Correct since when the nodes in the block of read_pool work for other lines. The files tell when a node went
    to a line for the first time, and not when it came back there. ``begun``, ``{(job, line): time}``, has when the
    present stretch began, as far as it was noted down."""
    if pool is None:
        return
    card = pool["standard"]
    for job, j in [*pool["jobs"].items(), *([(card["job"], card)] if card else ())]:
        if j["serving"] and j["since"] is not None:
            j["since"] = max(j["since"], begun.get((job, j["serving"]), 0))


def follow(spans, lent, looked, before, now):
    """What is new about the open ``spans`` when ``lent`` holds at ``now`` (see lent_now)::

        ({id: end}, [(job, owner, line, first)], due)

    the spans that are over, the new ones, and whether it is time to write down how far the others have
    come. ``looked`` is when this was asked before, None after a start, and ``before`` tells of a job when
    its last span was over. After a pause in which nobody looked, a span goes on when the file says that
    it began before the pause. One that is over ended when it was last seen, for nobody knows better."""
    seen = min(now, max([s.last for s in spans] + [looked or 0]))
    paused = now - seen > MAX_AGE
    stays = {s[1:4] for s in spans if s[1:4] in lent and (not paused or (lent[s[1:4]] or now) <= seen)}
    floor = {**before, **{s.job: s.first for s in spans}}
    first = {}
    for key, since in lent.items():
        if key not in stays:
            # The file keeps the time of the first visit to a line. When the node was at home since then, that
            # is not the beginning of this one, and nobody noted when it came back.
            known = since is not None and since >= max(seen - MAX_AGE, floor.get(key[0], 0))
            first[key] = since if known else now
    began = {key[0]: t for key, t in first.items()}
    over = {s.id: max(s.first, min(seen if paused else now, began.get(s.job, now)))
            for s in spans if s[1:4] not in stays}
    due = any(abs(now - s.last) >= NOTED_EVERY for s in spans if s.id not in over)
    return over, [key + (t,) for key, t in first.items()], due


def _spread(cells, t0, t1, since, step, cards):
    """Add ``cards`` from ``t0`` to ``t1`` to the card seconds in each step after ``since``."""
    t0, t1 = max(t0, since), min(t1, since + step * len(cells))
    i = int(max(0, t0 - since) / step)
    while t0 < t1:
        edge = min(t1, since + step * (i + 1))
        cells[i] += cards * (edge - t0)
        t0, i = edge, i + 1


def history_answer(spans, start, runs, home, now, hours):
    """The answer of /api/pool/history: how much the cards of each project worked for another one.

    ``spans`` and ``start`` are what Store.lending_since gives, ``runs`` my runs of those jobs, and ``home``
    has the project of each line; one without a project goes by its own name. ``course`` tells how many
    cards were lent in each of STEPS steps, on average, and None where nobody looked."""
    since, step, runs_of = now - hours * 3600, hours * 3600 / STEPS, {}
    for run in runs:
        runs_of.setdefault(run.name, []).append(run)
    read, pairs = [0.0] * STEPS, {}
    for s in spans:
        end = now if s.open and now - s.last <= MAX_AGE else s.last
        pair = home.get(s.owner) or s.owner, home.get(s.line) or s.line
        if not s.job:
            _spread(read, s.first, end, since, step, 1)
        elif pair[0] != pair[1]:
            cells = pairs.setdefault(pair, [0.0] * STEPS)
            for run in runs_of.get(s.job, ()):
                if run.started is not None and start is not None:
                    _spread(cells, max(start, s.first, run.started), min(end, end if run.ended is None else run.ended),
                            since, step, run.gpus)
    rows = [{"from": a, "to": b, "gpu_hours": round(sum(cells) / 3600, 2),
             "course": [round(c / step, 2) if c or known else None for c, known in zip(cells, read)]}
            for (a, b), cells in pairs.items()]
    return {"now": now, "hours": hours, "coverage_from": start, "from": since, "step": step,
            "pairs": sorted((r for r in rows if r["gpu_hours"]), key=lambda r: (-r["gpu_hours"], r["from"], r["to"]))}
