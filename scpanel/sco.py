"""Read-only access to the SenseCore ``sco`` command line tool.

Every invocation goes through :meth:`Sco.run`, which checks the allowlist
before any process is started. Output parsers for the JSON and table formats
printed by ``sco`` also live here.

Two commands are not reachable through :meth:`Sco.run`, each with one method that may
start it, with a fixed argument shape (validated names, no other flags):

- ``acp jobs exec``, used to read GPU figures with nvidia-smi: :meth:`Sco.gpu_query`, with
  a constant command line typed into the container shell.
- ``acp jobs stream-logs``, which only reads but never ends by itself:
  :meth:`Sco.stream_logs`, whose handle makes sure that it is stopped.
"""

import calendar
import json
import logging
import ntpath
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import threading
import time
import warnings

log = logging.getLogger("scpanel.sco")

_WINDOWS = os.name == "nt"
# The subprocess module defines these only on Windows.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
TASKKILL_TIMEOUT = 5

# Commands any caller may run through Sco.run. All of them only read.
ALLOWED_COMMANDS = (
    ("acp", "jobs", "list"),
    ("acp", "jobs", "describe"),
    ("acp", "jobs", "get-workers"),
    ("cci", "apps", "list"),
    ("afs", "dir-quota", "list"),
    ("version",),
)
# Allowed only through Sco.gpu_query (see check_exec_command); Sco.run refuses it.
EXEC_COMMAND = ("acp", "jobs", "exec")
# Allowed only through Sco.stream_logs (see check_logs_command); Sco.run refuses it.
LOGS_COMMAND = ("acp", "jobs", "stream-logs")
FORBIDDEN_FLAGS = ("--debug",)

ACTIVE_STATES = (
    "RUNNING", "STARTING", "QUEUEING", "WAITING", "INIT",
    "CREATING", "RESTARTING", "RECOVERING", "SUSPENDING",
)
ACTIVE_FILTER = " OR ".join('state="%s"' % s for s in ACTIVE_STATES)

JOB_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# Worker (pod) names, e.g. "pt-<32 hex digits>-worker-0": lower-case letters, digits and
# inner hyphens, at most 128 characters. They never start with "-", so cannot pass as a flag.
WORKER_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$")
_WORKSPACE_RE = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_NO_ITEMS_RE = re.compile(r"^no\s+[\w\s-]*\s+found\.?$", re.I)

DEFAULT_TIMEOUT = 60
DEFAULT_PAGE_SIZE = 200
MIN_PAGE_SIZE = 25
DEFAULT_MAX_PAGES = 20
MAX_CONCURRENCY = 3

# ------------------------------------------------------- GPU query over exec
#
# `sco acp jobs exec` needs a terminal. It is started on a pseudo-terminal; once the
# container shell is up, the constant line below is typed into it and everything printed
# between the two markers is read back. The markers are written split in two ("__X""Y__")
# so the shell's echo of the typed line never contains them.

MARK_BEGIN = "__SCPANEL_BEGIN__"
MARK_END = "__SCPANEL_END__"
MARK_GPU = "__SCPANEL_GPU__"
MARK_APPS = "__SCPANEL_APPS__"
MARK_NO_SMI = "__SCPANEL_NOSMI__"

GPU_QUERY_FIELDS = ("index,name,uuid,utilization.gpu,utilization.memory,memory.used,memory.total,"
                    "temperature.gpu,power.draw,power.limit")
GPU_APPS_FIELDS = "gpu_uuid,pid,used_memory"
# Utilisation is averaged over several readings taken during one exec: a single reading
# is often 0 on a busy GPU. `timeout` plus nvidia-smi's own loop gives about six readings
# in three seconds; containers without `timeout` take four readings one second apart.
GPU_SAMPLE_SECONDS = 3
GPU_SAMPLE_LOOP_MS = 500
GPU_FALLBACK_READINGS = 4
# The process list is read once, also under `timeout` when the container has it: nvidia-smi
# can hang on a GPU in a bad state, and the end marker must still come out.
GPU_APPS_SECONDS = 5


def _split_marker(mark):
    half = len(mark) // 2
    return '"%s""%s"' % (mark[:half], mark[half:])


def _gpu_query_script():
    """The line typed into the container shell.

    - The leading space and ``unset HISTFILE`` keep the line (and the session) out of the
      shell history file: a space-prefixed line is not recorded where HISTCONTROL has
      ignorespace, and without HISTFILE an interactive bash or zsh saves no history on exit.
      The exception is a zsh with INC_APPEND_HISTORY or SHARE_HISTORY and without
      HIST_IGNORE_SPACE: it writes each line as soon as it is entered, before it runs.
    - ``echo`` before the begin marker puts the marker at the start of a line even when a
      shell without line editing (dash, busybox sh) prints its prompt right before running a
      line that was typed ahead of it.
    - ``T`` and ``S`` are ``timeout`` and ``5`` when the container has ``timeout``; otherwise
      both are empty and ``$T $S`` expands to nothing (in sh, bash and zsh alike).
    - The trailing ``exit`` ends the shell as soon as the end marker is out, so nothing is
      left running in the container if the local side goes away.
    """
    smi = "nvidia-smi --query-gpu=$Q $F"
    return (
        " unset HISTFILE; echo; echo {begin}; "
        "if command -v nvidia-smi >/dev/null 2>&1; then "
        "Q={fields}; F=--format=csv,noheader,nounits; T=; S=; "
        "command -v timeout >/dev/null 2>&1 && T=timeout && S={apps_secs}; echo {gpu}; "
        "if [ -n \"$T\" ]; then timeout {secs} {smi} -lms {ms}; "
        "else for i in {loop}; do {smi}; sleep 1; done; fi; "
        "echo {apps}; $T $S nvidia-smi --query-compute-apps={apps_fields} $F; "
        "else echo {nosmi}; fi; "
        "echo {end}; exit"
    ).format(begin=_split_marker(MARK_BEGIN), end=_split_marker(MARK_END),
             gpu=_split_marker(MARK_GPU), apps=_split_marker(MARK_APPS),
             nosmi=_split_marker(MARK_NO_SMI), fields=GPU_QUERY_FIELDS, smi=smi,
             secs=GPU_SAMPLE_SECONDS, ms=GPU_SAMPLE_LOOP_MS, apps_secs=GPU_APPS_SECONDS,
             loop=" ".join(str(i + 1) for i in range(GPU_FALLBACK_READINGS)),
             apps_fields=GPU_APPS_FIELDS)


# Built from the constants above only; nothing from configuration or job data goes in.
GPU_QUERY_SCRIPT = _gpu_query_script()

EXEC_TIMEOUT = 45
# sco needs a few seconds to connect before the container shell reads input (measured
# about six seconds for the whole login).
EXEC_LOGIN_WAIT = 6.0
EXEC_EXIT_WAIT = 3.0
# After a timeout, Ctrl-C and "exit" are typed and the session gets this long to end by
# itself before it is killed. This is best effort: when sco leaves the local terminal in
# cooked mode, Ctrl-C only interrupts sco itself and never reaches the container.
EXEC_ABORT_WAIT = 1.0
EXEC_MAX_OUTPUT = 1 << 20
MAX_EXEC_CONCURRENCY = 6
# Rows and columns of the pseudo-terminal, wide enough that nothing wraps.
_WINSIZE = struct.pack("HHHH", 60, 240, 0, 0)

UNSUPPORTED_TTY = "本平台暂不支持显卡采样，sco exec 要用伪终端，Windows 上还没有实现"

# ---------------------------------------------------------------- log stream
#
# Tried by hand on the platform, `sco acp jobs stream-logs` says nothing for some two seconds,
# then prints about the last 1000 lines of a running job, and then the new ones as they come.
# It does not end by itself, not even without --follow, so a thread reads it and it is killed
# as soon as nobody needs it any more.

STREAM_IDLE = 30.0  # seconds without a read after which the call is stopped
STREAM_POLL = 0.2  # how often a running call looks whether it has to stop
STREAM_BUFFER = 1 << 20  # bytes held for the reader; past this the tool has to wait
STREAM_EXIT_WAIT = 2.0  # from the end of the output to the exit of the process
STREAM_KILL_WAIT = 5.0  # until a killed process is gone
# When the panel ends: a killed process that is still there after this long is left alone.
EXIT_KILL_WAIT, EXIT_KILL_POLL = 1.0, 0.02
# How an error message of sco itself starts. When it fails, that is the last line it prints.
_ERROR_STARTS = (b'{"level":"error"', b'{"level":"fatal"')
_ERROR_MAX = 1 << 16

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[@-Z\\-_=>]")


def tty_supported():
    """Whether exec can run here: it needs a pseudo-terminal (macOS and Linux)."""
    return os.name == "posix" and hasattr(os, "forkpty")


class ScoError(Exception):
    """A failed or refused sco call. ``kind`` is a stable machine-readable class."""

    def __init__(self, kind, message=""):
        Exception.__init__(self, "%s: %s" % (kind, message) if message else kind)
        self.kind = kind
        self.message = message or kind


def _check_flags(args):
    for a in args:
        for part in a.split("=", 1):
            if part.split("=", 1)[0] in FORBIDDEN_FLAGS:
                raise ScoError("forbidden_command", "flag not allowed: --debug")


def check_command(args):
    """Raise ScoError(kind="forbidden_command") unless ``args`` is an allowed read-only call.

    ``acp jobs exec`` and ``acp jobs stream-logs`` are always refused here; only
    :meth:`Sco.gpu_query` and :meth:`Sco.stream_logs` may run them.
    """
    if not isinstance(args, (list, tuple)) or not args or not all(isinstance(a, str) for a in args):
        raise ScoError("forbidden_command", "invalid argument list")
    if tuple(args[:len(EXEC_COMMAND)]) == EXEC_COMMAND:
        raise ScoError("forbidden_command", "exec is only allowed through the GPU query")
    if tuple(args[:len(LOGS_COMMAND)]) == LOGS_COMMAND:
        raise ScoError("forbidden_command", "stream-logs is only allowed through the log view")
    if not any(tuple(args[:len(path)]) == path for path in ALLOWED_COMMANDS):
        raise ScoError("forbidden_command", "not an allowed read-only command: %s" % " ".join(args[:3]))
    _check_flags(args)


def check_exec_command(args):
    """Raise ScoError(kind="forbidden_command") unless ``args`` is exactly
    ``acp jobs exec --workspace-name=<ws> --worker-name=<worker> <job> [--profile=<p>]``
    with every value matching its strict pattern."""
    if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
        raise ScoError("forbidden_command", "invalid argument list")
    if len(args) not in (6, 7) or tuple(args[:3]) != EXEC_COMMAND:
        raise ScoError("forbidden_command", "unexpected exec arguments")
    ws_flag, worker_flag, job = args[3], args[4], args[5]
    ok = (ws_flag.startswith("--workspace-name=") and _WORKSPACE_RE.fullmatch(ws_flag.split("=", 1)[1])
          and worker_flag.startswith("--worker-name=")
          and WORKER_NAME_RE.fullmatch(worker_flag.split("=", 1)[1])
          and JOB_NAME_RE.fullmatch(job))
    if ok and len(args) == 7:
        ok = args[6].startswith("--profile=") and _PROFILE_RE.fullmatch(args[6].split("=", 1)[1])
    if not ok:
        raise ScoError("forbidden_command", "unexpected exec arguments")
    _check_flags(args)


def check_logs_command(args):
    """Raise ScoError(kind="forbidden_command") unless ``args`` is exactly
    ``acp jobs stream-logs --workspace-name=<ws> <job> [--profile=<p>]`` with every value
    matching its strict pattern."""
    if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
        raise ScoError("forbidden_command", "invalid argument list")
    if len(args) not in (5, 6) or tuple(args[:3]) != LOGS_COMMAND:
        raise ScoError("forbidden_command", "unexpected stream-logs arguments")
    ws_flag, job = args[3], args[4]
    ok = (ws_flag.startswith("--workspace-name=") and _WORKSPACE_RE.fullmatch(ws_flag.split("=", 1)[1])
          and JOB_NAME_RE.fullmatch(job))
    if ok and len(args) == 6:
        ok = args[5].startswith("--profile=") and _PROFILE_RE.fullmatch(args[5].split("=", 1)[1])
    if not ok:
        raise ScoError("forbidden_command", "unexpected stream-logs arguments")
    _check_flags(args)


# Control characters other than newline and tab. sco exec starts each chunk of the
# container's output with a stray \x01 (the stream id of its framing), so a marker line
# can read "\x01__SCPANEL_END__".
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def strip_terminal(text):
    """Terminal output -> plain text: escape sequences, carriage returns and other control
    characters removed."""
    return _CTRL_RE.sub("", _ANSI_RE.sub("", text or "").replace("\r", ""))


def marked_section(text):
    """The lines printed between the begin and end markers, or None if either is missing."""
    lines = strip_terminal(text).split("\n")
    begin = None
    for i, line in enumerate(lines):
        s = line.strip()
        if begin is None:
            if s == MARK_BEGIN:
                begin = i
        elif s == MARK_END:
            return "\n".join(lines[begin + 1:i])
    return None


def classify_error(message):
    m = message or ""
    low = m.lower()
    if "received message larger than max" in low:
        return "too_large"
    if re.search(r"\b(401|403)\b", m) or any(w in low for w in (
            "unauthorized", "unauthenticated", "forbidden", "accesskey", "access key",
            "access_key", "signature", "credential", "permission denied")):
        return "auth"
    if re.search(r"\b404\b", m) or "notfound" in low or "not found" in low:
        return "not_found"
    if re.search(r"\b429\b", m) or "too many requests" in low:
        return "rate_limited"
    if "timeout" in low or "timed out" in low or "deadline exceeded" in low:
        return "timeout"
    return "server"


# What a failure means, for a person. The words of the platform itself are mostly English.
KIND_TEXT = {
    "auth": "平台不认这个 AccessKey",
    "timeout": "连不上平台，检查网络",
    "not_found": "平台上没有要找的东西",
    "rate_limited": "问得太频繁，平台暂时不答",
    "too_large": "平台的回答太大，读不完",
    "server": "平台出错了",
    "parse": "读不懂平台的回答",
    "not_installed": "没有找到 sco",
    "forbidden_command": "面板不许自己运行这个命令",
}


def is_barred(kind, message):
    """Whether the platform knows the account and refuses it all the same: 403, and not for want of a sign-in.
    js/core/status.js has the same rule."""
    said = (message or "").lower()
    return (kind == "auth" and bool(re.search(r"\b403\b|forbidden|permission denied", said))
            and not re.search("signature|access.?key|credential", said))


def explained(kind, message, missing=None):
    """Why a call failed, for a person: a sentence for the ``kind`` in front of what was said. A message in Chinese
    is one of the panel's own and needs none, but that nothing came back does not say what to do. ``missing``: what
    it means that nothing was found."""
    message = str(message or "").strip()
    if kind != "timeout" and re.search("[\u4e00-\u9fff]", message):
        return message
    text = "平台没有给这个账号权限" if is_barred(kind, message) else KIND_TEXT.get(kind, "平台出错了")
    if kind == "not_found" and missing:
        text = missing
    return "%s：%s" % (text, message) if message and message != kind else text


def source_fault(source, kind, message):
    """Why one of the sources of metrics.SOURCE_NAMES was not read, for a person."""
    return explained(kind, message, "没有这个 AFS 卷或目录" if source == "afs" else "没有这个工作空间")


def _short(text, limit=300):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def error_from_output(stdout, stderr):
    """Return the message of an ``{"level":"error"}`` line, or None."""
    sources = [stderr or ""]
    if stdout and not stdout.lstrip().startswith("["):
        sources.append(stdout)
    for text in sources:
        for line in text.splitlines():
            s = line.strip()
            if not s.startswith("{") or '"level"' not in s:
                continue
            try:
                obj = json.loads(s)
            except ValueError:
                continue
            if isinstance(obj, dict) and str(obj.get("level", "")).lower() in ("error", "fatal"):
                return str(obj.get("message") or obj.get("msg") or "unknown error")
    return None


def rfc3339(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(epoch)))


def is_empty_listing(text):
    s = (text or "").strip()
    return not s or bool(_NO_ITEMS_RE.match(s))


# ---------------------------------------------------------------- parsers

def parse_jobs_output(text):
    """Parse ``acp jobs list --format json`` output into a list of raw dicts."""
    if is_empty_listing(text):
        return []
    s = text.strip()
    start = min([i for i in (s.find("["), s.find("{")) if i >= 0] or [0])
    try:
        data = json.loads(s[start:])
    except ValueError:
        raise ScoError("server", "无法解析任务列表输出")
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    if isinstance(data, dict):
        for key in ("jobs", "items", "training_jobs", "trainingJobs"):
            if isinstance(data.get(key), list):
                return [d for d in data[key] if isinstance(d, dict)]
        if data.get("name"):
            return [data]
    raise ScoError("server", "无法解析任务列表输出")


def parse_json_object(text):
    s = (text or "").strip()
    start = s.find("{")
    try:
        data = json.loads(s[start:] if start >= 0 else s)
    except ValueError:
        raise ScoError("server", "无法解析任务详情输出")
    if not isinstance(data, dict):
        raise ScoError("server", "无法解析任务详情输出")
    return data


def _is_border(s):
    return s.startswith("+") and set(s) <= set("+-=|: ")


def _box_cells(line):
    s = line.strip()
    if not s.startswith("|"):
        return None
    inner = s[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    cells = []
    for c in inner.split("|"):
        # One space of padding on the left; trailing spaces are padding too.
        if c.startswith(" "):
            c = c[1:]
        cells.append(c.rstrip())
    return cells


def parse_box_table(text):
    """Split a ``+---+`` bordered table into header lines and data lines (lists of cells)."""
    header, rows = [], []
    borders = 0
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if _is_border(s):
            borders += 1
            continue
        cells = _box_cells(s)
        if cells is None:
            continue
        if borders <= 1:
            header.append([c.strip() for c in cells])
        else:
            rows.append(cells)
    return header, rows


def _column_index(header, wanted, default):
    if header:
        names = [h.lower() for h in header[0]]
        for i, n in enumerate(names):
            if n == wanted:
                return i
    return default


def _group_records(rows, ncols, starts):
    """Group wrapped table lines into records of per-column fragment lists."""
    records = []
    for cells in rows:
        cells = (list(cells) + [""] * ncols)[:ncols]
        if not records or starts(cells):
            records.append([[c] if c else [] for c in cells])
        else:
            for i, c in enumerate(cells):
                if c:
                    records[-1][i].append(c)
    return records


def split_display_and_name(fragments):
    """``["long-disp", "lay", "(name-", "1)"]`` -> ``("long-display", "name-1")``."""
    disp, name, in_name = [], [], False
    for f in fragments:
        if not in_name and f.startswith("("):
            in_name = True
        (name if in_name else disp).append(f)
    display = "".join(disp)
    n = "".join(name)
    if n.startswith("("):
        n = n[1:]
    if n.endswith(")"):
        n = n[:-1]
    if not n:
        n = display
    return display, n


_TIME_TABLE_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})\s*(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?\s*(?:([+-])(\d{2}):?(\d{2})?)?")


def parse_table_time(text):
    """``2026-12-08 01:15:09.848918 +0800 CST`` -> epoch seconds (UTC, whole seconds).

    Table output is printed in the local time zone of the machine running sco, followed
    by its UTC offset; the offset is applied. A time without an offset is taken as UTC.
    """
    m = _TIME_TABLE_RE.search(text or "")
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    try:
        t = float(calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)))
    except (ValueError, OverflowError):
        return None
    sign, oh, om = m.group(7), m.group(8), m.group(9)
    if sign:
        t -= (1 if sign == "+" else -1) * (int(oh) * 3600 + int(om or 0) * 60)
    return t


def _int_or_none(m):
    return int(m.group(1)) if m else None


def parse_cci(text, me=""):
    """Parse ``cci apps list`` table output."""
    if is_empty_listing(text):
        return []
    header, rows = parse_box_table(text)
    if not header and not rows:
        raise ScoError("server", "无法解析 CCI 输出")
    i_disp = _column_index(header, "display name", 0)
    i_cluster = _column_index(header, "cluster display name", 1)
    i_count = _column_index(header, "instance count", 2)
    i_spec = _column_index(header, "instance spec", 3)
    i_creator = _column_index(header, "creator", 5)
    i_time = _column_index(header, "create time", 6)
    i_state = _column_index(header, "state", 7)
    i_prio = _column_index(header, "priority", 8)
    ncols = max(len(header[0]) if header else 0, 9)

    def starts(cells):
        return bool(cells[i_state] or cells[i_prio] or cells[i_creator])

    apps = []
    for rec in _group_records(rows, ncols, starts):
        display, name = split_display_and_name(rec[i_disp])
        cluster_display, cluster = split_display_and_name(rec[i_cluster])
        count = "".join(rec[i_count])
        m = re.match(r"\s*(\d+)\s*/\s*(\d+)", count)
        ready, total = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
        spec_text = "".join(rec[i_spec])
        user = "".join(rec[i_creator])
        apps.append({
            "name": name,
            "display_name": display,
            "cluster": cluster,
            "cluster_display": cluster_display,
            "ready": ready,
            "total": total,
            "spec": spec_text.split("(", 1)[0].strip(),
            "gpus": _int_or_none(re.search(r"GPU:\s*(\d+)", spec_text)) or 0,
            "vcpu": _int_or_none(re.search(r"vCPU:\s*(\d+)", spec_text)),
            "mem_gib": _int_or_none(re.search(r"Memory:\s*(\d+)\s*GiB", spec_text)),
            "user": user,
            "mine": bool(me) and user == me,
            "created": parse_table_time("".join(rec[i_time])),
            "state": "".join(rec[i_state]).upper(),
            "priority": "".join(rec[i_prio]),
        })
    return apps


def parse_workers(text):
    """Parse ``acp jobs get-workers`` table output."""
    if is_empty_listing(text):
        return []
    header, rows = parse_box_table(text)
    i_name = _column_index(header, "worker_name", 0)
    i_res = _column_index(header, "resource", 1)
    i_host = _column_index(header, "host_ip", 2)
    i_pod = _column_index(header, "pod_ip", 3)
    i_phase = _column_index(header, "phase", 4)
    ncols = max(len(header[0]) if header else 0, 5)
    workers = []
    for rec in _group_records(rows, ncols, lambda cells: bool(cells[i_name])):
        workers.append({
            "name": "".join(rec[i_name]),
            "resource": " ".join(f.strip() for f in rec[i_res]),
            "host_ip": "".join(rec[i_host]),
            "pod_ip": "".join(rec[i_pod]),
            "phase": "".join(rec[i_phase]),
        })
    return workers


_UNITS = {"": 1, "B": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3,
          "T": 1024 ** 4, "P": 1024 ** 5, "E": 1024 ** 6}


def parse_size(text):
    """``"2.2 TB"`` -> bytes (1024-based); None if unparseable."""
    m = re.match(r"^\s*([\d.]+)\s*([KMGTPE]?)(?:i?B)?\s*$", text or "", re.I)
    if not m:
        return None
    try:
        return int(float(m.group(1)) * _UNITS[m.group(2).upper()])
    except ValueError:
        return None


def _int_text(text):
    t = (text or "").replace(",", "").strip()
    return int(t) if t.isdigit() else None


_AFS_KEYS = {
    "ID": "id",
    "DIR PATH": "dir",
    "FILE QUANTITY QUOTA": "files_quota",
    "USED FILE QUANTITY": "used_files",
    "CAPACITY QUOTA": "quota_text",
    "USED CAPACITY": "used_text",
    "RUNNING STATE": "state",
}


def _slice_row(line, cols):
    values = []
    for k, (start, _) in enumerate(cols):
        end = cols[k + 1][0] if k + 1 < len(cols) else len(line)
        values.append(line[start:end].strip())
    # A column start falling inside a word means the row is not aligned to the header.
    aligned = all(start == 0 or start >= len(line) or line[start - 1] == " " or line[start] == " "
                  for start, _ in cols)
    if not aligned:
        parts = re.split(r"\s{2,}", line.strip())
        if len(parts) == len(cols):
            values = parts
    return values


def parse_afs(text):
    """Parse ``afs dir-quota list`` (whitespace-aligned table)."""
    lines = [l.rstrip("\r\n") for l in (text or "").splitlines() if l.strip()]
    if not lines or is_empty_listing(text):
        return []
    hi = None
    for i, l in enumerate(lines):
        up = l.upper()
        if "DIR PATH" in up and "CAPACITY" in up:
            hi = i
            break
    if hi is None:
        raise ScoError("server", "无法解析 AFS 输出")
    cols = [(m.start(), m.group(0).upper()) for m in re.finditer(r"\S+(?: \S+)*", lines[hi])]
    rows = []
    for line in lines[hi + 1:]:
        values = _slice_row(line, cols)
        raw = {_AFS_KEYS.get(name, name.lower()): v for (_, name), v in zip(cols, values)}
        files_quota = _int_text(raw.get("files_quota"))
        rows.append({
            "id": raw.get("id", ""),
            "dir": raw.get("dir", ""),
            "used_text": raw.get("used_text", ""),
            "quota_text": raw.get("quota_text", ""),
            "used_bytes": parse_size(raw.get("used_text")),
            "quota_bytes": parse_size(raw.get("quota_text")),
            "used_files": _int_text(raw.get("used_files")),
            "files_quota": files_quota if files_quota else None,  # 0 means no limit
            "state": raw.get("state", ""),
        })
    return rows


# ---------------------------------------------------------------- runner

def sco_candidates(configured="", environ=None, windows=None):
    """Paths where sco may be installed, most specific first (PATH is searched after these).

    The official installers put sco in ``$SCO_HOME/bin`` when that is set and in
    ``~/.sco/bin`` otherwise. On Windows the installer script prefers ``%HOME%`` over the
    user profile folder when HOME is set, so that location is tried as well.
    """
    env = os.environ if environ is None else environ
    windows = _WINDOWS if windows is None else windows
    exe_name = "sco.exe" if windows else "sco"
    found = []

    def add(path):
        if path and path not in found:
            found.append(path)

    if configured:
        add(os.path.expanduser(configured))
    if env.get("SCO_PATH"):
        add(os.path.expanduser(env["SCO_PATH"]))
    if env.get("SCO_HOME"):
        add(os.path.join(os.path.expanduser(env["SCO_HOME"]), "bin", exe_name))
    add(os.path.join(os.path.expanduser("~"), ".sco", "bin", exe_name))
    if windows and env.get("HOME"):
        add(os.path.join(env["HOME"], ".sco", "bin", exe_name))
    return found


def find_executable(configured=""):
    """Locate sco: the configured path, $SCO_PATH, the install locations, then PATH."""
    for c in sco_candidates(configured):
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return shutil.which("sco.exe" if _WINDOWS else "sco")


def _system_tool(name, environ=None):
    """Full path of a program in the Windows system folder, so a file of the same name in
    the working directory or early on PATH is never run instead."""
    env = os.environ if environ is None else environ
    root = env.get("SystemRoot") or env.get("SYSTEMROOT") or env.get("windir")
    if root:
        path = ntpath.join(root, "System32", name)
        if os.path.isfile(path):
            return path
    return name


class _TtyChild:
    """A sco process on a pseudo-terminal (POSIX only).

    The child is a session leader (forkpty calls setsid), so its process group id is its
    pid and one killpg ends it together with anything it started. Reaping and the
    registry entry change together under ``lock``, so Sco.kill_all, which signals under
    the same lock, never signals a pid that was already reaped and could be reused.
    """

    def __init__(self, argv, env, lock, registry):
        import fcntl
        import termios
        self.lock = lock
        self.registry = registry
        self.status = None
        with warnings.catch_warnings():
            # Python 3.12 warns about forking a multi-threaded process. The child only
            # sets the window size and calls execve, so it never touches locks that
            # another thread could have held at the moment of the fork.
            warnings.simplefilter("ignore", DeprecationWarning)
            pid, fd = os.forkpty()
        if pid == 0:  # child
            try:
                try:
                    fcntl.ioctl(1, termios.TIOCSWINSZ, _WINSIZE)
                except Exception:
                    pass
                os.execve(argv[0], argv, env)
            except BaseException:
                pass
            os._exit(127)
        self.pid, self.fd = pid, fd
        registry.add(pid)

    def poll(self):
        """Reap the child if it has exited; True once it has."""
        with self.lock:
            if self.status is None and self.pid in self.registry:
                try:
                    pid, status = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    pid, status = self.pid, 0
                if pid:
                    self.status = status
                    self.registry.discard(self.pid)
            return self.status is not None

    def read(self, timeout):
        """Bytes from the terminal; b"" at end of output; None if nothing came in ``timeout``."""
        try:
            ready, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
        except (OSError, ValueError):
            return b""
        if not ready:
            return None
        try:
            return os.read(self.fd, 65536)
        except OSError:  # EIO once the other side of the terminal is closed
            return b""

    def write(self, data):
        try:
            os.write(self.fd, data)
            return True
        except OSError:
            return False

    def close(self):
        """Close the terminal, kill the process group if still running, and reap it."""
        try:
            os.close(self.fd)
        except OSError:
            pass
        with self.lock:
            if self.status is None and self.pid in self.registry:
                for kill in (os.killpg, os.kill):
                    try:
                        kill(self.pid, signal.SIGKILL)
                        break
                    except OSError:
                        continue
        deadline = time.monotonic() + 5
        while not self.poll() and time.monotonic() < deadline:
            time.sleep(0.02)
        with self.lock:
            self.registry.discard(self.pid)


def _converse(child, script, timeout, login_wait, exit_wait=EXEC_EXIT_WAIT, abort_wait=EXEC_ABORT_WAIT):
    """Wait for the login, type ``script``, read until the end marker, then leave.

    Returns everything the terminal printed (decoded). Raises ScoError("timeout") when the
    end marker does not arrive in time; before that, Ctrl-C and ``exit`` are typed in case
    they reach the container shell. A query stuck in the container is ended by the
    ``timeout`` and the trailing ``exit`` of the query line itself.
    """
    start = time.monotonic()
    deadline = start + timeout
    end_mark = MARK_END.encode("ascii")
    buf = bytearray()

    def pump(until, stop_at_end):
        while True:
            now = time.monotonic()
            if now >= until:
                return "time"
            chunk = child.read(min(0.25, until - now))
            if chunk is None:
                if child.poll():
                    # Exited: whatever is still buffered in the terminal comes next.
                    rest = child.read(0.1)
                    while rest:
                        buf.extend(rest)
                        rest = child.read(0.05)
                    return "eof"
                continue
            if not chunk:
                child.poll()
                return "eof"
            buf.extend(chunk)
            if len(buf) > EXEC_MAX_OUTPUT:
                return "big"
            if stop_at_end and end_mark in buf:
                return "end"

    def text():
        return bytes(buf).decode("utf-8", "replace")

    if pump(min(deadline, start + login_wait), False) == "eof":
        return text()  # sco ended before the shell came up (login failed)
    if not child.write(script.encode("utf-8") + b"\n"):
        return text()
    how = pump(deadline, True)
    if how == "time":
        if child.write(b"\x03") and pump(time.monotonic() + min(0.2, abort_wait), False) != "eof" \
                and child.write(b"exit\n"):
            pump(time.monotonic() + abort_wait, False)
        raise ScoError("timeout", "exec 超过 %d 秒没有完成" % timeout)
    if how == "big":
        raise ScoError("parse", "exec 的输出过大")
    if how == "end":
        child.write(b"exit\n")
        pump(min(deadline, time.monotonic() + exit_wait), False)
    return text()


def taskkill_tree(pid):
    """Windows: kill process ``pid`` and all its descendants. True on success.

    The sco launcher starts the regional sco.exe as a child; killing only the launcher would
    leave that child running and holding our output pipes open.
    """
    try:
        result = subprocess.run([_system_tool("taskkill.exe"), "/F", "/T", "/PID", str(int(pid))],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=TASKKILL_TIMEOUT,
                                creationflags=CREATE_NO_WINDOW, check=False)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        log.warning("taskkill failed: %s", e)
        return False
    return result.returncode == 0


def _read_pipe(pipe, on_text):
    """Hand everything that comes out of ``pipe`` to ``on_text``, until its end."""
    with pipe:
        while True:
            try:
                data = os.read(pipe.fileno(), 65536)
            except OSError:
                return
            if not data:
                return
            on_text(data)


def _exit_code(proc, timeout):
    """Exit code of ``proc``, or None if it is still running after ``timeout`` seconds."""
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def _may_be_error(line):
    """Whether ``line`` (bytes, possibly cut short) can be the error sco fails with."""
    line = line.lstrip()
    return 0 < len(line) <= _ERROR_MAX and any(line.startswith(s) or s.startswith(line) for s in _ERROR_STARTS)


class LogStream:
    """A running ``acp jobs stream-logs`` call, as :meth:`Sco.stream_logs` returns it.

    A thread collects what the call prints and :meth:`read` hands it over. The call is
    stopped, and its process group killed, by :meth:`close`, by Sco.kill_all, and when nobody
    has read for STREAM_IDLE seconds, so that a forgotten one does not go on for ever.
    """

    def __init__(self, run, exiting=lambda: False, clock=time.monotonic):
        self._exiting = exiting
        self._clock = clock
        self._cond = threading.Condition()
        self._buf = bytearray()
        self._error = None
        self._closed = self._idle = False  # why the call has to end
        self._over = False  # it has to end
        self._done = False  # it has ended
        self._readers = 0
        self._read_at = clock()
        self._thread = threading.Thread(target=self._collect, args=(run,), name="sco-logs", daemon=True)
        self._thread.start()

    def _collect(self, run):
        error = None
        try:
            run(self._on_text, self._stopped)
            if self._idle:
                error = ScoError("timeout", "日志超过 %d 秒没有人读取，已断开" % STREAM_IDLE)
        except ScoError as e:
            error = e
        except Exception as e:
            # Only the type: the text of the error could quote the log.
            log.warning("stream-logs failed: %s", type(e).__name__)
            error = ScoError("server", "内部错误：%s" % type(e).__name__)
        with self._cond:
            self._error, self._done = error, True
            self._cond.notify_all()

    def _stopped(self):
        """Whether the call has to end. True once is true for good: the text that comes after
        that is dropped, so nothing may follow it."""
        with self._cond:
            if not self._over:
                self._idle = not self._readers and self._clock() - self._read_at >= STREAM_IDLE
                self._over = self._closed or self._idle or self._exiting()
            return self._over

    def _on_text(self, data):
        with self._cond:
            # When the reader is behind, the tool waits. Dropping text instead could lose the
            # line that says that a private key follows, which the masking in logs.py needs.
            while len(self._buf) >= STREAM_BUFFER and not self._stopped():
                self._cond.wait(STREAM_POLL)
            if not self._stopped():
                self._buf += data
                self._cond.notify_all()

    def read(self, timeout=0.0, limit=STREAM_BUFFER):
        """What was printed since the last call, at most ``limit`` bytes of it; None when nothing
        came within ``timeout`` seconds, b"" at the end of the output. Raises ScoError when sco
        failed, once everything printed before that has been read."""
        deadline = time.monotonic() + timeout
        with self._cond:
            self._readers += 1
            try:
                while not (self._buf or self._done or self._closed):
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return None
                    self._cond.wait(left)
                data = bytes(self._buf[:limit])
                del self._buf[:limit]
                self._cond.notify_all()
            finally:
                self._readers -= 1
                self._read_at = self._clock()
            if not data and self._error is not None and not self._closed:
                raise ScoError(self._error.kind, self._error.message)
            return data

    def close(self):
        """Stop the call and wait until its processes are gone; does nothing the second time."""
        with self._cond:
            self._closed = True
            self._buf.clear()
            self._cond.notify_all()
        self._thread.join(STREAM_KILL_WAIT)


class Sco:
    """Read-only sco client. Subclasses may override :meth:`_exec`, :meth:`_exec_tty` and
    :meth:`_stream` only."""

    def __init__(self, path="", profile="", timeout=DEFAULT_TIMEOUT):
        self.path = path
        self.profile = profile
        self.timeout = timeout
        self.page_size = DEFAULT_PAGE_SIZE
        self.login_wait = EXEC_LOGIN_WAIT
        self._sem = threading.BoundedSemaphore(MAX_CONCURRENCY)
        # exec sessions last several seconds each; they have their own limit so they never
        # hold up the regular listing calls.
        self._tty_sem = threading.BoundedSemaphore(MAX_EXEC_CONCURRENCY)
        self._procs = set()
        self._tty_pids = set()
        self._procs_lock = threading.Lock()
        self._closed = False

    def configure(self, path="", profile=""):
        self.path = path
        self.profile = profile

    def executable(self):
        return find_executable(self.path)

    def _start(self, args, **kwargs):
        """Start sco in a process group of its own. The process is in ``_procs``, where
        kill_all finds it, until the caller takes it out again."""
        exe = self.executable()
        if not exe:
            raise ScoError("not_installed", "找不到 sco 可执行文件")
        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        # Table output prints times in the local zone; ask for UTC. Go ignores TZ on
        # Windows, so the parser applying the printed UTC offset is what makes times right.
        env["TZ"] = "UTC"
        if _WINDOWS:
            # No console window may flash up when the windowless desktop app runs sco.exe.
            kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        elif os.name == "posix":
            kwargs["start_new_session"] = True
        with self._procs_lock:
            if self._closed:
                raise ScoError("server", "面板正在退出")
            try:
                proc = subprocess.Popen([exe] + list(args), stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, env=env, **kwargs)
            except OSError as e:
                raise ScoError("not_installed", "无法启动 sco：%s" % e.strerror)
            self._procs.add(proc)
        return proc

    # Low-level execution: returns (returncode, stdout, stderr).
    def _exec(self, args, timeout):
        proc = self._start(args, stderr=subprocess.PIPE)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill(proc)
            raise ScoError("timeout", "sco 超过 %d 秒没有返回" % timeout)
        finally:
            with self._procs_lock:
                self._procs.discard(proc)
        return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    # Low-level execution on a pseudo-terminal: types ``script`` once the session is up and
    # returns everything printed. Only gpu_query calls it, after check_exec_command.
    def _exec_tty(self, args, script, timeout):
        if not tty_supported():
            raise ScoError("unsupported", UNSUPPORTED_TTY)
        exe = self.executable()
        if not exe:
            raise ScoError("not_installed", "找不到 sco 可执行文件")
        argv = [exe] + list(args)
        env = dict(os.environ)
        env.update(NO_COLOR="1", TZ="UTC", TERM="dumb")
        with self._procs_lock:
            if self._closed:
                raise ScoError("server", "面板正在退出")
            try:
                child = _TtyChild(argv, env, self._procs_lock, self._tty_pids)
            except OSError as e:
                raise ScoError("not_installed", "无法启动 sco：%s" % (e.strerror or e))
        try:
            text = _converse(child, script, timeout, self.login_wait)
        finally:
            child.close()
        if child.status is not None and os.WIFEXITED(child.status) and os.WEXITSTATUS(child.status) == 127 \
                and not text.strip():
            raise ScoError("not_installed", "无法启动 sco")
        return text

    # Low-level log stream: hands everything sco prints to ``on_text`` (bytes, cut anywhere)
    # until ``stopped()`` is true or the output ends. Only stream_logs calls it, after
    # check_logs_command, on a thread of its own.
    def _stream(self, args, on_text, stopped):
        # Both outputs in one pipe: it is not documented which of them carries the log.
        proc = self._start(args, stderr=subprocess.STDOUT, bufsize=0)
        held = bytearray()  # the last line, as long as it can turn out to be sco's own error
        passed = False  # whether anything was handed over yet

        def feed(data):
            nonlocal passed
            held.extend(data)
            last = held.rfind(b"\n", 0, len(held.rstrip())) + 1
            cut = last if _may_be_error(bytes(held[last:])) else len(held)
            if cut:
                passed = True
                on_text(bytes(held[:cut]))
                del held[:cut]

        # A thread, because a pipe cannot be waited for with a time limit on every system.
        reader = threading.Thread(target=_read_pipe, args=(proc.stdout, feed), name="sco-logs-pipe", daemon=True)
        rc = None
        try:
            reader.start()
            while reader.is_alive() and not stopped():
                reader.join(STREAM_POLL)
            if not reader.is_alive():
                rc = _exit_code(proc, STREAM_EXIT_WAIT)
        finally:
            if rc is None:
                self._stop(proc, reader)
            with self._procs_lock:
                self._procs.discard(proc)
        if rc is None or stopped():
            return
        msg = error_from_output("", held.decode("utf-8", "replace"))
        if msg is not None and (rc != 0 or not passed):
            raise ScoError(classify_error(msg), _short(msg))
        if held:
            on_text(bytes(held))
        if rc != 0:
            raise ScoError("server", "sco 退出码 %d" % rc)

    @staticmethod
    def _signal(proc):
        if _WINDOWS:
            if taskkill_tree(proc.pid):
                return
            try:
                proc.kill()
            except OSError:
                pass
            return
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass

    def _stop(self, proc, reader):
        """Kill the process group of ``proc``, whose output ``reader`` reads. A child that is being
        started at that moment can survive, so this goes on until the pipe is closed, which all
        of them hold."""
        deadline = time.monotonic() + STREAM_KILL_WAIT
        while True:
            self._signal(proc)
            if reader.is_alive():
                reader.join(STREAM_POLL)
            if not reader.is_alive() or time.monotonic() >= deadline:
                break
        # Not before: as long as nobody has waited for it, the number of its group stays its own.
        _exit_code(proc, STREAM_KILL_WAIT)

    @classmethod
    def _kill(cls, proc):
        """Kill the process group of ``proc`` and read its output to the end. Again and again, for the reason
        given in _stop. Windows has no groups: with the launcher gone, taskkill finds nothing more."""
        deadline = time.monotonic() + STREAM_KILL_WAIT
        while True:
            cls._signal(proc)
            try:
                proc.communicate(timeout=STREAM_KILL_WAIT if _WINDOWS else STREAM_POLL)
            except subprocess.TimeoutExpired:
                if time.monotonic() < deadline:
                    continue
            except Exception:
                pass
            return

    def kill_all(self):
        """Kill every sco process still running and refuse to start new ones (used on exit). A child that is being
        started at that moment can survive and keep the call waiting, so this goes on for a moment until all calls
        have ended."""
        with self._procs_lock:
            self._closed = True
            procs, ttys = set(self._procs), set(self._tty_pids)
        left, open_ttys = procs, ttys
        deadline = time.monotonic() + EXIT_KILL_WAIT
        while left or open_ttys:
            for proc in left:
                self._signal(proc)
            with self._procs_lock:
                # Signalled under the lock: a pid is removed from the set (under the same lock)
                # as it is reaped, so every pid here still belongs to our child.
                for pid in open_ttys & self._tty_pids:
                    for kill in (os.killpg, os.kill):
                        try:
                            kill(pid, signal.SIGKILL)
                            break
                        except OSError:
                            continue
            if _WINDOWS or time.monotonic() >= deadline:
                break
            time.sleep(EXIT_KILL_POLL)
            with self._procs_lock:
                # A process that was waited for is over, and its number can be somebody else's by now.
                left = {proc for proc in procs & self._procs if proc.returncode is None}
                open_ttys = ttys & self._tty_pids
        return len(procs) + len(ttys)

    def run(self, args, timeout=None):
        """Run an allowed sco command and return stdout; raise ScoError on failure."""
        return self._run_both(args, timeout)[0]

    def _run_both(self, args, timeout=None):
        check_command(args)
        full = list(args)
        if self.profile and args[0] != "version":
            full.append("--profile=%s" % self.profile)
            check_command(full)
        if self._closed:
            raise ScoError("server", "面板正在退出")
        with self._sem:
            rc, out, err = self._exec(full, timeout or self.timeout)
        msg = error_from_output(out, err)
        if msg is not None:
            raise ScoError(classify_error(msg), _short(msg))
        if rc != 0:
            lines = [l.strip() for l in (err or "").splitlines() if l.strip()]
            detail = _short(lines[-1]) if lines else "sco 退出码 %d" % rc
            raise ScoError(classify_error(detail), detail)
        return out, err

    # -------------------------------------------------------- commands

    def version(self):
        out, err = self._run_both(["version"], timeout=min(20, self.timeout))
        # The version banner goes to stderr; stdout carries a component table.
        for text in (err, out):
            m = re.search(r"^\s*Version:\s*(\S+)", text or "", re.M)
            if m:
                return m.group(1)
        lines = [l.strip() for l in (out or "").splitlines() if l.strip()]
        return lines[0] if lines else ""

    def list_jobs(self, workspace, page_size=None, max_pages=DEFAULT_MAX_PAGES, filter_expr=None,
                  created_after=None, created_before=None, user_name=None,
                  on_page=None, keep=True):
        """List jobs with pagination, dedupe by name and page-size halving.

        ``on_page(pages_done, new_items)`` is called after each page.
        """
        size = page_size or self.page_size
        page, pages = 1, 0
        seen, results = set(), []
        while pages < max_pages:
            args = ["acp", "jobs", "list", "--workspace-name=%s" % workspace,
                    "--page-size=%d" % size, "--page-token=%d" % page, "--format", "json"]
            if filter_expr:
                args += ["--filter", filter_expr]
            if created_after is not None:
                args.append("--created-after=%s" % rfc3339(created_after))
            if created_before is not None:
                args.append("--created-before=%s" % rfc3339(created_before))
            if user_name:
                args.append("--user-name=%s" % user_name)
            try:
                items = parse_jobs_output(self.run(args))
            except ScoError as e:
                if e.kind == "too_large" and size > MIN_PAGE_SIZE:
                    new_size = max(MIN_PAGE_SIZE, size // 2)
                    page = (page - 1) * size // new_size + 1  # keep the same offset
                    size = new_size
                    if page_size is None:
                        self.page_size = min(self.page_size, size)
                    log.info("job page too large, retrying with page size %d", size)
                    continue
                raise
            pages += 1
            fresh = []
            for it in items:
                name = it.get("name")
                if not name or name in seen:
                    continue
                seen.add(name)
                fresh.append(it)
            if keep:
                results.extend(fresh)
            if on_page:
                on_page(pages, fresh)
            if len(items) < size or not fresh:
                break
            page += 1
        return results

    def list_active_jobs(self, workspace, **kw):
        return self.list_jobs(workspace, filter_expr=ACTIVE_FILTER, **kw)

    def describe_job(self, workspace, name):
        if not JOB_NAME_RE.fullmatch(name or ""):
            raise ScoError("not_found", "非法任务名")
        out = self.run(["acp", "jobs", "describe", name, "--workspace-name=%s" % workspace,
                        "--format", "json"])
        return parse_json_object(out)

    def get_workers(self, workspace, name):
        if not JOB_NAME_RE.fullmatch(name or ""):
            raise ScoError("not_found", "非法任务名")
        return parse_workers(self.run(["acp", "jobs", "get-workers", name,
                                       "--workspace-name=%s" % workspace]))

    def gpu_query(self, workspace, name, worker, timeout=None):
        """Run the constant nvidia-smi query in one worker of one job; returns the text
        printed between the markers (see gpu.parse_smi).

        This is the only way to start ``acp jobs exec``. The job, worker and workspace
        names must match strict patterns; the command typed into the container is the
        module constant GPU_QUERY_SCRIPT and takes no input at all.
        """
        if not JOB_NAME_RE.fullmatch(name or ""):
            raise ScoError("not_found", "非法任务名")
        if not WORKER_NAME_RE.fullmatch(worker or ""):
            raise ScoError("not_found", "非法 worker 名")
        if not _WORKSPACE_RE.fullmatch(workspace or ""):
            raise ScoError("forbidden_command", "非法工作空间名")
        args = ["acp", "jobs", "exec", "--workspace-name=%s" % workspace, "--worker-name=%s" % worker, name]
        if self.profile:
            args.append("--profile=%s" % self.profile)
        check_exec_command(args)
        if not tty_supported():
            raise ScoError("unsupported", UNSUPPORTED_TTY)
        if self._closed:
            raise ScoError("server", "面板正在退出")
        timeout = timeout or EXEC_TIMEOUT
        with self._tty_sem:
            text = self._exec_tty(args, GPU_QUERY_SCRIPT, timeout)
        section = marked_section(text)
        if section is not None:
            return section
        plain = strip_terminal(text)
        msg = error_from_output("", plain)
        if msg is not None:
            kind = classify_error(msg)
            raise ScoError("login" if kind == "server" else kind, _short(msg))
        if MARK_BEGIN in plain:
            raise ScoError("parse", "exec 的输出不完整")
        lines = [l.strip() for l in plain.splitlines() if l.strip() and MARK_BEGIN[:6] not in l]
        detail = _short(lines[-1]) if lines else "sco 没有输出"
        kind = classify_error(detail)
        raise ScoError("login" if kind == "server" else kind, "没能进入容器：%s" % detail)

    def stream_logs(self, workspace, name):
        """Follow the log of one running job; returns a :class:`LogStream`.

        This is the only way to start ``acp jobs stream-logs``. The job and workspace names
        must match strict patterns. Returns at once: sco starts on the stream's own thread,
        and what goes wrong there is raised by the stream's ``read``.
        """
        if not JOB_NAME_RE.fullmatch(name or ""):
            raise ScoError("not_found", "非法任务名")
        if not _WORKSPACE_RE.fullmatch(workspace or ""):
            raise ScoError("forbidden_command", "非法工作空间名")
        args = ["acp", "jobs", "stream-logs", "--workspace-name=%s" % workspace, name]
        if self.profile:
            args.append("--profile=%s" % self.profile)
        check_logs_command(args)
        if self._closed:
            raise ScoError("server", "面板正在退出")
        return LogStream(lambda on_text, stopped: self._stream(args, on_text, stopped),
                         exiting=lambda: self._closed)

    def list_cci_apps(self, workspace, me=""):
        return parse_cci(self.run(["cci", "apps", "list", "-w", workspace, "--page-size", "500"]), me)

    def afs_dir_quota(self, volume_id, afs_dir):
        return parse_afs(self.run(["afs", "dir-quota", "list", "-i", volume_id, "-d", afs_dir]))
