"""Read-only access to the SenseCore ``sco`` command line tool.

Every invocation goes through :meth:`Sco.run`, which checks the allowlist
before any process is started. Output parsers for the JSON and table formats
printed by ``sco`` also live here.
"""

import calendar
import json
import logging
import ntpath
import os
import re
import shutil
import signal
import subprocess
import threading
import time

log = logging.getLogger("scpanel.sco")

_WINDOWS = os.name == "nt"
# The subprocess module defines these only on Windows.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
TASKKILL_TIMEOUT = 5

ALLOWED_COMMANDS = (
    ("acp", "jobs", "list"),
    ("acp", "jobs", "describe"),
    ("acp", "jobs", "get-workers"),
    ("cci", "apps", "list"),
    ("afs", "dir-quota", "list"),
    ("version",),
)
FORBIDDEN_FLAGS = ("--debug",)

ACTIVE_STATES = (
    "RUNNING", "STARTING", "QUEUEING", "WAITING", "INIT",
    "CREATING", "RESTARTING", "RECOVERING", "SUSPENDING",
)
ACTIVE_FILTER = " OR ".join('state="%s"' % s for s in ACTIVE_STATES)

JOB_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_NO_ITEMS_RE = re.compile(r"^no\s+[\w\s-]*\s+found\.?$", re.I)

DEFAULT_TIMEOUT = 60
DEFAULT_PAGE_SIZE = 200
MIN_PAGE_SIZE = 25
DEFAULT_MAX_PAGES = 20
MAX_CONCURRENCY = 3


class ScoError(Exception):
    """A failed or refused sco call. ``kind`` is a stable machine-readable class."""

    def __init__(self, kind, message=""):
        Exception.__init__(self, "%s: %s" % (kind, message) if message else kind)
        self.kind = kind
        self.message = message or kind


def check_command(args):
    """Raise ScoError(kind="forbidden_command") unless ``args`` is an allowed read-only call."""
    if not isinstance(args, (list, tuple)) or not args or not all(isinstance(a, str) for a in args):
        raise ScoError("forbidden_command", "invalid argument list")
    if not any(tuple(args[:len(path)]) == path for path in ALLOWED_COMMANDS):
        raise ScoError("forbidden_command", "not an allowed read-only command: %s" % " ".join(args[:3]))
    for a in args:
        for part in a.split("=", 1):
            if part.split("=", 1)[0] in FORBIDDEN_FLAGS:
                raise ScoError("forbidden_command", "flag not allowed: --debug")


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


class Sco:
    """Read-only sco client. Subclasses may override :meth:`_exec` only."""

    def __init__(self, path="", profile="", timeout=DEFAULT_TIMEOUT):
        self.path = path
        self.profile = profile
        self.timeout = timeout
        self.page_size = DEFAULT_PAGE_SIZE
        self._sem = threading.BoundedSemaphore(MAX_CONCURRENCY)
        self._procs = set()
        self._procs_lock = threading.Lock()
        self._closed = False

    def configure(self, path="", profile=""):
        self.path = path
        self.profile = profile

    def executable(self):
        return find_executable(self.path)

    # Low-level execution: returns (returncode, stdout, stderr).
    def _exec(self, args, timeout):
        exe = self.executable()
        if not exe:
            raise ScoError("not_installed", "找不到 sco 可执行文件")
        env = dict(os.environ)
        env["NO_COLOR"] = "1"
        # Table output prints times in the local zone; ask for UTC. Go ignores TZ on
        # Windows, so the parser applying the printed UTC offset is what makes times right.
        env["TZ"] = "UTC"
        kwargs = {}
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
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=env, **kwargs)
            except OSError as e:
                raise ScoError("not_installed", "无法启动 sco：%s" % e.strerror)
            self._procs.add(proc)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill(proc)
            raise ScoError("timeout", "sco 超过 %d 秒没有返回" % timeout)
        finally:
            with self._procs_lock:
                self._procs.discard(proc)
        return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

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

    @classmethod
    def _kill(cls, proc):
        cls._signal(proc)
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass

    def kill_all(self):
        """Kill every sco process still running and refuse to start new ones (used on exit)."""
        with self._procs_lock:
            self._closed = True
            procs = list(self._procs)
        for proc in procs:
            self._signal(proc)
        return len(procs)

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
        if not JOB_NAME_RE.match(name or ""):
            raise ScoError("not_found", "非法任务名")
        out = self.run(["acp", "jobs", "describe", name, "--workspace-name=%s" % workspace,
                        "--format", "json"])
        return parse_json_object(out)

    def get_workers(self, workspace, name):
        if not JOB_NAME_RE.match(name or ""):
            raise ScoError("not_found", "非法任务名")
        return parse_workers(self.run(["acp", "jobs", "get-workers", name,
                                       "--workspace-name=%s" % workspace]))

    def list_cci_apps(self, workspace, me=""):
        return parse_cci(self.run(["cci", "apps", "list", "-w", workspace, "--page-size", "500"]), me)

    def afs_dir_quota(self, volume_id, afs_dir):
        return parse_afs(self.run(["afs", "dir-quota", "list", "-i", volume_id, "-d", afs_dir]))
