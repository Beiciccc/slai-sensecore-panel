"""Local HTTP server: the web UI and a token-protected JSON API, bound to 127.0.0.1."""

import csv
import hmac
import html
import io
import json
import logging
import os
import platform
import secrets
import socket
import socketserver
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__, analytics
from . import aoss as aoss_mod
from . import config as config_mod
from . import gpu as gpu_mod
from . import metrics, model, paths
from . import pool as pool_mod
from .answers import SPOT_HOURS
from .collector import doctor_checks
from .logs import LogError, LogManager
from .sco import JOB_NAME_RE, ScoError, explained

log = logging.getLogger("scpanel.server")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
# The cookie name carries the port: browsers share cookies across ports of one host, so
# each panel instance needs its own name.
COOKIE_PREFIX = "scpanel_t_"
TOKEN_HEADER = "X-SCPanel-Token"
MAX_BODY = 65536
MAX_RECENT_JOBS = 2000
MAX_USAGE_DAYS = analytics.MAX_DAYS
MAX_EXPORT_HOURS = 336
MAX_POINTS = 600  # of a course over time in one answer
JSON_TYPE = "application/json; charset=utf-8"
CSV_TYPE = "text/csv; charset=utf-8"
LAUNCH_CODE_TTL = 120
MAX_LAUNCH_CODES = 32

_WINDOWS = os.name == "nt"
# Only Linux lists every socket with its owner in /proc/net/tcp (see peer_uid).
_LINUX = sys.platform.startswith("linux")
# Defined by the socket module only on Windows. The Windows headers define it as ~SO_REUSEADDR
# with the Windows value of SO_REUSEADDR (4), which differs from Linux (2) and macOS (4).
SO_EXCLUSIVEADDRUSE = getattr(socket, "SO_EXCLUSIVEADDRUSE", ~0x0004)

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}

NOT_FOUND = "没有这个地址"
INTERNAL_ERROR = "面板自己出错了，原因写在它的日志里"
BAD_JOB_NAME = "任务名不对，只能有小写字母、数字和连字符"

LANDING = ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
           "<title>SLAI 算力面板</title></head><body style=\"font-family:-apple-system,"
           "sans-serif;padding:3em;line-height:1.6\"><h1>SLAI 算力面板</h1>"
           "<p>请从应用菜单或命令行打印的链接打开。</p></body></html>")

TIME_FIELDS = ("created", "started", "completed", "suspended", "updated")

# index.html carries this empty tag. When the page is opened with the token (the ?t= link
# or the X-SCPanel-Token header) it is filled in, so the front end can keep the token and
# send it in the X-SCPanel-Token header. The cookie never carries the token: it holds a
# separate secret that only allows GET requests.
TOKEN_META = b'<meta name="scpanel-token" content="">'
HTML_TAG = b'<html lang="zh-CN">'
# Demo copies mark the page title (and tell the front end through the meta tag), so a demo
# window can never be mistaken for the real one; the desktop app finds its window by title.
DEMO_META = b'<meta name="scpanel-demo" content="">'
DEMO_MARK = "（演示数据）"
TITLE_TAG = "<title>SLAI 算力面板</title>".encode("utf-8")


def _iso_utc(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else ""


def build_summary(snap):
    """Small status block for the menu bar; ``mine`` is None when no account name is set."""
    s = snap["summary"]
    keys = ("running_gpus", "queued_gpus", "running_jobs", "queued_jobs")
    has_me = bool(snap["config"].get("user_name"))
    mine = {k: s["mine"][k] for k in keys} if has_me else None
    ws = {k: s["ws"][k] for k in keys}
    src = snap["sources"]["jobs_active"]
    if snap["setup_required"]:
        status = "setup"
    elif src["ok"] is False and (src["updated_at"] is None or src.get("fails", 0) >= 3
                                 or src.get("error_kind") in ("auth", "not_installed")):
        status = "error"
    elif src["ok"] is not True or snap.get("stopped") or any(v.get("stale") for v in snap["sources"].values()):
        status = "stale"
    else:
        status = "ok"
    if snap["setup_required"]:
        title = "未设置"
    else:
        base = mine if has_me else ws
        title = "▶%d ⏳%d" % (base["running_jobs"], base["queued_jobs"])
    # Cards that hold on to a node and do not compute are shown on the page only: they do not put the
    # menu bar and tray into the alert state, so they are counted apart.
    gpu_idle = sum(1 for a in snap["alerts"] if a.get("kind") == "gpu_idle")
    return {"status": status, "title": title, "mine": mine, "ws": ws,
            "alerts": len(snap["alerts"]) - gpu_idle, "gpu_idle": gpu_idle,
            "updated_at": _iso_utc(src.get("updated_at")), "demo": snap.get("demo", False)}


def _flatten(row, prefix=""):
    """The cells of one row for a CSV file, those of the dicts in it with both names: "eta.p50"."""
    out = {}
    for k, v in row.items():
        key = prefix + k
        if isinstance(v, str):  # a program that opens the file takes what begins like this for a formula
            out[key] = "'" + v if v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
        elif isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        elif isinstance(v, list):
            out[key] = json.dumps(v, ensure_ascii=False)
        elif isinstance(v, bool):
            out[key] = "true" if v else "false"  # as in the JSON export
        elif k in TIME_FIELDS and v is not None:
            out[key] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v))
        else:
            out[key] = v
    return out


def _ordered(row, fields):
    """``row`` with ``fields`` first, in that order; any other keys follow as they come."""
    out = {k: row[k] for k in fields if k in row}
    out.update((k, v) for k, v in row.items() if k not in out)
    return out


def _columns(rows, fields=()):
    """The columns of a table: ``fields``, then what else is in ``rows``, in the order it first appears."""
    return list(dict.fromkeys(list(fields) + [k for r in rows for k in r]))


def _csv_head(columns):
    return "\ufeff" + _csv_lines([dict(zip(columns, columns))], columns)


def _csv_lines(rows, columns):
    buf = io.StringIO()
    csv.writer(buf).writerows(map(r.get, columns) for r in map(_flatten, rows))
    return buf.getvalue()


def to_csv(rows, fields=()):
    """CSV text. ``fields`` fixes the order of the leading columns (and the header of an
    empty export); columns not listed follow in the order they first appear."""
    columns = _columns(map(_flatten, rows), fields)
    return _csv_head(columns) + _csv_lines(rows, columns)


# The rows of two weeks are too many to have all of them in memory, as rows and as text. These two make the text of
# one page of rows after the other, and nothing before the first page has been read.

def csv_pieces(pages, columns):
    head = _csv_head(columns)
    for rows in pages:
        yield head + _csv_lines(rows, columns)
        head = ""
    yield head


def json_pieces(pages, columns):
    """Together what json.dumps gives for a list of all rows, with an indent of 1."""
    head = "["
    for rows in pages:
        if rows:
            yield head + json.dumps([{c: r.get(c) for c in columns} for r in rows], ensure_ascii=False, indent=1)[1:-2]
            head = ","
    yield "[]" if head == "[" else "\n]"


def _int_arg(q, key, default, lo, hi):
    try:
        v = int((q.get(key) or [default])[0])
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


class BadArgument(ValueError):
    """An argument of an address that makes no sense; the message is for a person."""


def _choice_arg(q, key, choices):
    """One of ``choices``, the first of them when nothing is asked for."""
    v = (q.get(key) or [choices[0]])[0]
    if v not in choices:
        raise BadArgument("%s 只能是 %s 或 %s" % (key, "、".join(choices[:-1]), choices[-1]))
    return v


def _days_arg(q, default, now):
    """The days that a table or a report is about: ``month=2026-11``, ``from=2026-12-14&to=2026-12-20``, or else
    ``days=``, that many up to today. What analytics.which_days makes of them."""
    asked = {name: (q.get(key) or [None])[0] for key, name in (("month", "month"), ("from", "first"), ("to", "last"))}
    try:
        return analytics.which_days(now, _int_arg(q, "days", default, 1, MAX_USAGE_DAYS), **asked)
    except ValueError as e:
        raise BadArgument(str(e))


def _run_key(q):
    """``key=<job name>:<uid>``: one run of a job, see model.job_key."""
    key = (q.get("key") or [""])[0]
    name, colon, uid = key.partition(":")
    if not colon or not JOB_NAME_RE.fullmatch(name) or len(uid) > 100 or not uid.isprintable():
        raise BadArgument("key 要写成任务名、冒号和 uid，例如 pt-demo0001:1a2b3c")
    return key


class PanelApp:
    """Everything the request handler needs."""

    def __init__(self, cfg_store, store, collector, sco, notifier=None, data_dir="", demo=False,
                 token=None, clock=time.time):
        self.cfg_store = cfg_store
        self.store = store
        self.collector = collector
        self.sco = sco
        self.notifier = notifier
        self.data_dir = data_dir
        self.demo = demo
        self.token = token or secrets.token_urlsafe(24)
        self.cookie_secret = secrets.token_urlsafe(24)
        self.clock = clock
        # The logs of my running jobs that a page has open.
        self.logs = LogManager(cfg_store, sco, lambda: collector.snapshot()["jobs"], wall=self.clock)
        collector.on_round = self._after_round
        # Port the server listens on; set by whoever calls make_server (see launch_url).
        self.port = None
        self._launch_codes = {}  # code -> time.monotonic() deadline
        self._launch_lock = threading.Lock()

    def _after_round(self):
        """Not every page says that it is gone, so whether somebody still reads the logs is looked at after every
        round, and which of their runs are over."""
        self.logs.after_round(self.collector.snapshot()["sources"]["jobs_active"]["updated_at"])

    def close(self):
        """Stop what the requests have started: every open log is a process of sco."""
        self.logs.close_all()

    def ended_runs(self, hours, known=()):
        """All runs that ended in the last ``hours``, newest first, in pages. ``known`` are rows of the snapshot:
        it can tell more about a run than the store."""
        now, me, last = self.clock(), self.cfg_store.get()["user_name"], None
        known = {model.job_key(j): j for j in known}
        while True:
            page = self.store.ended_since(now - hours * 3600, last)
            if not page:
                return
            last = page[-1][:2]
            yield [known.get(key) or self.collector.with_project(model.refresh(job, now, me))
                   for _, key, job in page if job]

    # One-time launch codes stand in for the token in links that other programs see. The
    # desktop app opens its window by starting a browser with the link on its command line,
    # and on Linux every user can read any process's command line in /proc. A code works
    # once and only for a short while, so a copy read after the browser has used it is
    # worthless. Before that, another user could race the browser to it; on Linux the
    # handler therefore refuses a code from a connection that /proc/net/tcp shows belongs
    # to another user (see peer_uid), and leaves the code for the browser.

    def issue_launch_code(self, ttl=LAUNCH_CODE_TTL):
        """Return a new code that opens the page like ``?t=<token>``: once, within ``ttl`` s."""
        code = secrets.token_urlsafe(18)
        now = time.monotonic()
        with self._launch_lock:
            for c, deadline in list(self._launch_codes.items()):
                if deadline <= now:
                    del self._launch_codes[c]
            while len(self._launch_codes) >= MAX_LAUNCH_CODES:
                del self._launch_codes[min(self._launch_codes, key=self._launch_codes.get)]
            self._launch_codes[code] = now + ttl
        return code

    def redeem_launch_code(self, code):
        """True if ``code`` is an unused, unexpired launch code; it is used up either way."""
        if not code:
            return False
        given = code.encode("utf-8", "replace")
        now = time.monotonic()
        with self._launch_lock:
            match = None
            for c in self._launch_codes:
                if hmac.compare_digest(c.encode("ascii"), given):
                    match = c
            if match is None:
                return False
            return now < self._launch_codes.pop(match)

    def launch_url(self):
        """Link that opens the panel once, carrying a fresh launch code instead of the token."""
        if self.port is None:
            raise RuntimeError("PanelApp.port is not set")
        return "http://127.0.0.1:%d/?c=%s" % (self.port, self.issue_launch_code())


def _read_proc_net(name):
    with open("/proc/net/" + name, "r", encoding="ascii", errors="replace") as f:
        return f.read()


def _proc_net_address(ip):
    """An address the way /proc/net/tcp and tcp6 print it: each 32-bit word as hex, in host
    byte order (so 127.0.0.1 is 0100007F on little-endian machines)."""
    raw = socket.inet_pton(socket.AF_INET6 if ":" in ip else socket.AF_INET, ip)
    return "".join("%08X" % struct.unpack("=I", raw[i:i + 4])[0] for i in range(0, len(raw), 4))


def peer_uid(client_address, server_address, read=_read_proc_net):
    """The uid that owns the client end of a connection to this server, or None if not found.

    The client's socket is the row whose local end is the client's address and whose remote
    end is the server's (the server's own accepted socket has the two the other way round).
    A client may also connect from an IPv6 socket to the IPv4-mapped address, so tcp6 is
    searched as well. ``read(name)`` returns the text of /proc/net/<name>."""
    client_ip, client_port = client_address[:2]
    server_ip, server_port = server_address[:2]
    wanted = {
        "tcp": ("%s:%04X" % (_proc_net_address(client_ip), client_port),
                "%s:%04X" % (_proc_net_address(server_ip), server_port)),
    }
    if ":" not in client_ip and ":" not in server_ip:
        wanted["tcp6"] = ("%s:%04X" % (_proc_net_address("::ffff:" + client_ip), client_port),
                          "%s:%04X" % (_proc_net_address("::ffff:" + server_ip), server_port))
    for name, (local, remote) in wanted.items():
        try:
            text = read(name)
        except OSError:
            continue  # for example no IPv6 support
        for line in text.splitlines()[1:]:
            f = line.split()
            if len(f) > 7 and f[1].upper() == local and f[2].upper() == remote:
                try:
                    return int(f[7])
                except ValueError:
                    return None
    return None


class PanelHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # A page asks for about ten things when it opens, and several windows may be open. With the standard 5 the
    # system turns some of them away while the threads for the others are being started.
    request_queue_size = 64
    # Whether a launch code is only accepted from this user's own connections, and how
    # /proc/net is read; tests replace both to run the check on any system.
    check_peer_uid = _LINUX
    read_proc_net = staticmethod(_read_proc_net)
    # On Windows SO_REUSEADDR lets a second socket bind a port that is already listening,
    # so a busy port would go unnoticed and another program could take ours over.
    # SO_EXCLUSIVEADDRUSE (set in server_bind) is the Windows way to own a port.
    allow_reuse_address = not _WINDOWS

    def server_bind(self):
        if _WINDOWS:
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, SO_EXCLUSIVEADDRUSE, 1)
        # Skip the reverse DNS lookup done by HTTPServer.server_bind.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


class Handler(BaseHTTPRequestHandler):
    server_version = "scpanel/" + __version__
    sys_version = ""

    @property
    def app(self):
        return self.server.app

    def log_message(self, fmt, *args):
        # Only the path is logged; the query string may carry the token. A request whose first
        # line makes no sense has none.
        log.debug("%s %s", self.command, getattr(self, "path", "").partition("?")[0])

    # ------------------------------------------------------------ helpers

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in ("127.0.0.1:%d" % port, "localhost:%d" % port)

    @staticmethod
    def _equal(value, secret):
        return bool(value) and hmac.compare_digest(value.encode("utf-8"), secret.encode("utf-8"))

    def _match(self, value):
        return self._equal(value, self.app.token)

    def _header_ok(self):
        return self._match(self.headers.get(TOKEN_HEADER) or "")

    def _from_other_user(self):
        """True when the connection is known to come from another user's process (Linux).

        A lookup that fails or finds nothing lets the request through: the check only
        narrows a race on shared machines and must not lock out the browser."""
        srv = self.server
        getuid = getattr(os, "getuid", None)
        if not getattr(srv, "check_peer_uid", False) or getuid is None:
            return False
        try:
            uid = peer_uid(self.client_address, srv.server_address, srv.read_proc_net)
        except (OSError, ValueError) as e:
            log.debug("cannot look up the client's user: %s", e)
            return False
        if uid is None:
            log.debug("no /proc/net entry for the client connection")
            return False
        return uid != getuid()

    def _cookie_name(self):
        return COOKIE_PREFIX + str(self.server.server_address[1])

    def _cookie_ok(self):
        # Parsed by hand: other local web apps on 127.0.0.1 set cookies of all shapes, and
        # one malformed cookie must not hide ours.
        name = self._cookie_name()
        for raw in self.headers.get_all("Cookie") or ():
            for part in raw.split(";"):
                k, sep, v = part.strip().partition("=")
                if sep and k.strip() == name and self._equal(v.strip().strip('"'), self.app.cookie_secret):
                    return True
        return False

    def _head(self, status, ctype, headers=None, length=None):
        """The head of an answer. One without a length ends where the connection is closed."""
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send(self, status, body, ctype, headers=None):
        self._head(status, ctype, headers, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def _stream(self, pieces, ctype, headers=None):
        """Send an answer that is made while it is sent. The first piece comes before the head: when nothing can
        be read, that is an answer of its own. What fails later can only be said where the text breaks off."""
        first = next(pieces)
        self._head(200, ctype, headers)
        self.wfile.write(first.encode("utf-8", "replace"))
        try:
            for piece in pieces:
                self.wfile.write(piece.encode("utf-8", "replace"))
        except OSError:
            raise  # nobody reads it any more
        except Exception:
            log.exception("GET %s broke off", self._address()[0])
            self.wfile.write("\n中断了，后面的没有读到\n".encode("utf-8"))

    def _json(self, status, obj, headers=None):
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")
        self._send(status, body, JSON_TYPE, headers)

    def _answer(self, name, **args):
        """One of the statistics, see answers.py; ``args`` are checked."""
        self._send(200, self.app.collector.answers.text(name, **args), JSON_TYPE)

    def _error(self, status, message, **extra):
        payload = {"error": message}
        payload.update(extra)
        self._json(status, payload)

    # ------------------------------------------------------------- routing

    def _address(self):
        """The path of the request and its arguments, ``(None, None)`` when it is no address."""
        try:
            parts = urlsplit(self.path)
            return parts.path, parse_qs(parts.query)
        except ValueError:
            return None, None

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "不让从这个地址访问面板", kind="host")
        path, q = self._address()
        if path is None:
            return self._error(400, "这个地址读不懂")
        try:
            if path in ("/", "/index.html"):
                return self._index(q)
            if path in ("/favicon.svg", "/favicon.ico"):
                return self._favicon()
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path.startswith("/api/"):
                if path != "/api/health" and not (self._header_ok() or self._cookie_ok()):
                    return self._error(401, "要从应用菜单或命令行打印的链接打开面板")
                handler = GET_ROUTES.get(path)
                if handler is None:
                    return self._error(404, NOT_FOUND)
                try:
                    return handler(self, q)
                except BadArgument as e:
                    return self._error(400, str(e))
            return self._error(404, NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("GET %s failed", path)
            try:
                self._error(500, INTERNAL_ERROR)
            except OSError:
                pass

    def do_POST(self):
        if not self._host_ok():
            return self._error(403, "不让从这个地址访问面板", kind="host")
        path, _ = self._address()
        if path is None:
            return self._error(400, "这个地址读不懂")
        if not self._header_ok():
            return self._error(403, "请求头里没有 %s，或者它不对" % TOKEN_HEADER)
        origin = self.headers.get("Origin")
        port = self.server.server_address[1]
        if origin and origin.lower() not in ("http://127.0.0.1:%d" % port, "http://localhost:%d" % port):
            return self._error(403, "不让别的网页改面板", kind="origin")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._error(400, "请求的长度写得不对")
        if length > MAX_BODY:
            return self._error(413, "请求太大，最多 %d KB" % (MAX_BODY // 1024))
        raw = self.rfile.read(length) if length > 0 else b""
        body = None
        if raw.strip():
            try:
                body = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):  # the latter for thousands of brackets
                return self._error(400, "请求体不是合法的 JSON")
        handler = POST_ROUTES.get(path)
        if handler is None:
            return self._error(404, NOT_FOUND)
        try:
            return handler(self, body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            log.exception("POST %s failed", path)
            self._error(500, INTERNAL_ERROR)

    # ------------------------------------------------------------ pages

    def _index(self, q):
        headers = {}
        t = (q.get("t") or [""])[0]
        c = (q.get("c") or [""])[0]
        if c and self._from_other_user():
            # Treated as no code at all, and not used up: the browser it was meant for can
            # still open the page with it.
            log.warning("launch code refused: the request comes from another user's process")
            c = ""
        with_token = False
        # A used or expired launch code counts as no token at all.
        if (t and self._match(t)) or (c and self.app.redeem_launch_code(c)):
            headers["Set-Cookie"] = "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (
                self._cookie_name(), self.app.cookie_secret)
            with_token = True
        elif self._header_ok():
            with_token = True
        elif not self._cookie_ok():
            return self._send(401, LANDING.encode("utf-8"), "text/html; charset=utf-8")
        index = os.path.join(paths.web_dir(), "index.html")
        try:
            with open(index, "rb") as f:
                body = f.read()
        except OSError:
            body = LANDING.replace("请从应用菜单或命令行打印的链接打开。", "界面文件缺失。").encode("utf-8")
        if with_token:
            filled = '<meta name="scpanel-token" content="%s">' % html.escape(self.app.token, quote=True)
            body = body.replace(TOKEN_META, filled.encode("utf-8"), 1)
        if self.app.demo:
            body = body.replace(DEMO_META, b'<meta name="scpanel-demo" content="1">', 1)
            body = body.replace(TITLE_TAG, TITLE_TAG.replace(b"</title>", DEMO_MARK.encode("utf-8")
                                                             + b"</title>"), 1)
        # Paint the saved theme on the first frame instead of after /api/config returns.
        try:
            theme = (self.app.cfg_store.get().get("ui") or {}).get("theme")
        except Exception:
            theme = None
        if theme in ("light", "dark"):
            body = body.replace(HTML_TAG, b'<html lang="zh-CN" data-theme="' + theme.encode("ascii") + b'">', 1)
        self._send(200, body, "text/html; charset=utf-8", headers)

    def _favicon(self):
        icon = os.path.join(paths.web_dir(), "favicon.svg")
        if not os.path.isfile(icon):
            return self._error(404, NOT_FOUND)
        with open(icon, "rb") as f:
            self._send(200, f.read(), "image/svg+xml")

    def _static(self, rel):
        if not (self._cookie_ok() or self._header_ok()):
            return self._error(401, "要从应用菜单或命令行打印的链接打开面板")
        rel = unquote(rel)
        segments = rel.split("/")
        if (not rel or "\\" in rel or "\x00" in rel or rel.startswith("/")
                or any(s in ("", ".", "..") for s in segments)):
            return self._error(404, NOT_FOUND)
        base = os.path.realpath(paths.web_dir())
        full = os.path.realpath(os.path.join(base, *segments))
        if not full.startswith(base + os.sep) or not os.path.isfile(full):
            return self._error(404, NOT_FOUND)
        ctype = CONTENT_TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream")
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    # -------------------------------------------------------------- API

    def api_health(self, q):
        self._json(200, {"ok": True, "version": __version__})

    def api_about(self, q):
        self._json(200, {"version": __version__, "demo": self.app.demo, "data_dir": self.app.data_dir,
                         "python": platform.python_version()})

    def api_snapshot(self, q):
        """Everything about now. With ``since``, the generated_at of the last answer, one that has
        not changed is not sent again: a page asks several times a minute. That nothing is collected
        any more is news, though."""
        snap = self.app.collector.snapshot()
        try:
            unchanged = float((q.get("since") or ["nan"])[0]) == snap["generated_at"]
        except ValueError:
            unchanged = False
        if unchanged and not snap["stopped"]:
            return self._json(200, {"unchanged": True, "generated_at": snap["generated_at"]})
        # The preferences are those of now: they can be saved without a new snapshot.
        ui = self.app.cfg_store.get()["ui"]
        self._json(200, dict(snap, config=dict(snap["config"], ui=ui)))

    def api_summary(self, q):
        self._json(200, build_summary(self.app.collector.snapshot()))

    def _hours(self, q, default=24):
        """How far back to look: as far as the panel keeps its records at most."""
        return _int_arg(q, "hours", default, 1, self.app.cfg_store.get()["retention_days"] * 24)

    def api_history(self, q):
        hours, now = self._hours(q), self.app.clock()
        # The steps are counted from the epoch, so the window begins and ends in the middle of one.
        points = self.app.store.history_steps(now - hours * 3600, hours * 3600 / (MAX_POINTS - 1))
        self._json(200, {"hours": hours, "points": points})

    def api_waits(self, q):
        hours = _int_arg(q, "hours", 24, 1, 24 * 7)
        now = self.app.clock()
        jobs = self.app.store.jobs_started_since(now - hours * 3600)
        self._json(200, metrics.waits_report(jobs, now, hours))

    def api_jobs(self, q):
        if _choice_arg(q, "scope", ("active", "recent")) == "active":
            return self._json(200, {"jobs": self.app.collector.snapshot()["jobs"]})
        me, hours, now = self.app.cfg_store.get()["user_name"], self._hours(q), self.app.clock()
        jobs = self.app.store.jobs_over_since(now - hours * 3600, MAX_RECENT_JOBS)
        self._json(200, {"jobs": [self.app.collector.with_project(model.refresh(j, now, me)) for j in jobs]})

    def api_job(self, q):
        name = (q.get("name") or [""])[0]
        if not JOB_NAME_RE.fullmatch(name):
            return self._error(400, BAD_JOB_NAME)
        cfg = self.app.cfg_store.get()
        if not cfg["workspace"]:
            return self._error(409, "还没有设置工作空间")
        now = self.app.clock()
        sco = self.app.sco
        try:
            job = model.normalize_job(sco.describe_job(cfg["workspace"], name), cfg["user_name"], now)
        except ScoError as e:
            return self._error(404 if e.kind == "not_found" else 502,
                               explained(e.kind, e.message, "平台上没有这个任务"), kind=e.kind)
        with self.app.collector.storing():
            self.app.store.upsert_jobs([job], seen=now)
        result = {"job": self.app.collector.with_project(job), "workers": []}
        if model.is_active(job):
            try:
                result["workers"] = sco.get_workers(cfg["workspace"], name)
            except ScoError as e:
                result["workers_error"] = explained(e.kind, e.message)
        self._json(200, result)

    def api_job_history(self, q):
        """What the panel knows about one run: its cards, the events, runs with the same display name."""
        found = self.app.collector.answers.history(_run_key(q))
        if found is None:
            return self._error(404, "面板里没有这个任务的记录")
        self._json(200, found)

    def api_runs(self, q):
        self._answer("runs", hours=self._hours(q), scope=_choice_arg(q, "scope", ("mine", "all")))

    def api_series(self, q):
        by, scope = _choice_arg(q, "by", ("project", "cluster", "quota")), _choice_arg(q, "scope", ("mine", "all"))
        if by == "project" and scope == "all":
            raise BadArgument("只有自己的任务分项目，by=project 时 scope 只能是 mine")
        self._answer("series", hours=self._hours(q), by=by, scope=scope)

    def api_usage(self, q):
        self._answer("usage", **_days_arg(q, 14, self.app.clock()))

    def api_spot(self, q):
        self._answer("spot", hours=self._hours(q, SPOT_HOURS))

    def api_forecast(self, q):
        self._answer("forecast")

    def api_report(self, q):
        self._answer("report", **_days_arg(q, 7, self.app.clock()))

    def api_gpu_matrix(self, q):
        self._answer("matrix", hours=self._hours(q, 6), ended=_choice_arg(q, "all", ("0", "1")) == "1",
                     more=_choice_arg(q, "more", ("0", "1")) == "1")

    def api_gpu(self, q):
        """Latest GPU figures of each of my running nodes, with the sampler's status."""
        cfg = self.app.cfg_store.get()
        now = self.app.clock()
        sampler = self.app.collector.gpu
        self._json(200, {"status": sampler.status(cfg, now), "nodes": sampler.nodes_view(cfg, now)})

    def api_gpu_history(self, q):
        hours, now = self._hours(q), self.app.clock()
        points = gpu_mod.downsample(self.app.store.gpu_history_since(now - hours * 3600), MAX_POINTS)
        self._json(200, {"hours": hours, "points": points})

    def api_aoss_history(self, q):
        """Totals of each configured bucket after every good scan (for the growth figure)."""
        cfg, hours, now = self.app.cfg_store.get(), self._hours(q, 168), self.app.clock()
        self._json(200, {"hours": hours, "buckets": self.app.collector.aoss.history(cfg, now - hours * 3600)})

    def api_pool_history(self, q):
        """How much the cards of each project worked for another one, see pool.history_answer."""
        app, hours, now = self.app, self._hours(q), self.app.clock()
        start, spans = app.store.lending_since(now - hours * 3600)
        runs = app.store.runs_named({s.job for s in spans if s.job}, app.cfg_store.get()["user_name"])
        # A line that has no file any more keeps the project it was known to work on, if there still is one.
        there, pool = {p["id"] for p in app.collector.answers.grouper.projects()}, app.collector.snapshot()["pool"]
        home = {line: p for line, p in (app.store.kv_get("ws:pool_lines") or {}).items() if p in there}
        home.update({row["line"]: row["project"] for row in (pool["lines"] if pool else ()) if row.get("project")})
        self._json(200, pool_mod.history_answer(spans, start, runs, home, now, hours))

    def api_events(self, q):
        """The events after an id, oldest first, for a program that must not miss one; or those before an id,
        newest first, for a page that goes back in time. ``runs=0`` leaves out what happened to single runs, the kinds
        that begin with job_. ``more``: whether there are more of these events further on in the same direction."""
        limit, runs = _int_arg(q, "limit", 100, 1, 500), _choice_arg(q, "runs", ("1", "0")) == "1"
        if "after" in q and "before" in q:
            raise BadArgument("after 和 before 只能用一个")
        if "before" in q:
            events = self.app.store.events_before(_int_arg(q, "before", 2 ** 62, 0, 2 ** 62), limit + 1, runs)
        else:
            events = self.app.store.events_after(_int_arg(q, "after", 0, 0, 2 ** 62), limit + 1, runs)
        self._json(200, {"events": events[:limit], "more": len(events) > limit})

    def api_messages(self, q):
        """The notifications that go to the desktop, for a shell that shows them itself: see Collector.tell."""
        noted = self.app.collector.messages(_int_arg(q, "after", 0, 0, 2 ** 53))
        self._json(200, {k: [{f: m[f] for f in m if f != "shown"} for m in some if m["shown"]] for k, some in noted.items()})

    def api_config_get(self, q):
        self._json(200, self.app.cfg_store.get())

    def api_export(self, q):
        what = _choice_arg(q, "what", ("active", "recent", "users", "clusters"))
        fmt = _choice_arg(q, "fmt", ("csv", "json"))
        key = "jobs" if what == "active" else what
        rows = self.app.collector.snapshot()[key]
        # Active and recent jobs come from different places (memory and the database), so
        # give both the same fixed column order.
        fields = model.JOB_FIELDS + ("project", "serving") if key in ("jobs", "recent") else ()
        name = "scpanel-%s-%s.%s" % (what, time.strftime("%Y%m%d-%H%M"), fmt)
        headers = {"Content-Disposition": 'attachment; filename="%s"' % name}
        if what == "recent":  # those in the snapshot are only the newest few hundred
            pages = self.app.ended_runs(_int_arg(q, "hours", 24, 1, MAX_EXPORT_HOURS), rows)
            if fmt == "json":
                return self._stream(json_pieces(pages, _columns(rows, fields)), JSON_TYPE, headers)
            return self._stream(csv_pieces(pages, _columns(map(_flatten, rows), fields)), CSV_TYPE, headers)
        if fmt == "json":
            body = json.dumps([_ordered(r, fields) for r in rows], ensure_ascii=False, indent=1)
            return self._send(200, body.encode("utf-8", "replace"), JSON_TYPE, headers)
        self._send(200, to_csv(rows, fields).encode("utf-8", "replace"), CSV_TYPE, headers)

    def api_doctor(self, q):
        checks = doctor_checks(self.app.cfg_store.get(), self.app.sco, self.app.data_dir,
                               aoss=self.app.collector.aoss)
        self._json(200, {"checks": checks})

    def api_config_post(self, body):
        if not isinstance(body, dict):
            return self._error(400, "设置的格式不对，应该是一组名字和值")
        try:
            cfg = self.app.cfg_store.update(body, from_api=True)
        except config_mod.ConfigError as e:
            return self._error(400, str(e))
        if set(body) - {"ui"}:  # display preferences alone change nothing here
            self.app.logs.sweep()
            self.app.collector.settings_changed()
        self._json(200, cfg)

    def api_launch_link(self, body):
        """A link for a browser that a shell opens: with a code that works once, because a browser keeps the
        addresses it has opened."""
        self._json(200, {"url": self.app.launch_url()})

    def api_refresh(self, body):
        self.app.collector.wake()
        self._json(200, {"ok": True})

    def api_gpu_sample(self, body):
        """The page's "sample now" button; refused within 60 seconds of the previous press."""
        result = self.app.collector.gpu.request_round()
        if result.get("ok"):
            return self._json(200, result)
        reason = result.get("reason")
        if reason == "rate_limited":
            wait = int(result.get("retry_after") or gpu_mod.MANUAL_MIN_INTERVAL)
            return self._json(429, dict(result, error="请 %d 秒后再试" % wait), {"Retry-After": str(wait)})
        text = gpu_mod.REASON_TEXT.get(reason, "现在不能采样")
        self._json(409, dict(result, error=text))

    def api_aoss_scan(self, body):
        """The page's "scan now" button for AOSS; refused within 60 seconds of the previous press."""
        result = self.app.collector.aoss.request_scan()
        if result.get("ok"):
            return self._json(200, result)
        if result.get("reason") == "rate_limited":
            wait = int(result.get("retry_after") or aoss_mod.MANUAL_MIN_INTERVAL)
            return self._json(429, dict(result, error="请 %d 秒后再试" % wait), {"Retry-After": str(wait)})
        text = {"disabled": "AOSS 扫描没有打开", "no_buckets": "还没有填写要扫描的存储桶"}.get(
            result.get("reason"), "现在不能扫描")
        self._json(409, dict(result, error=text))

    # Nothing of a log is written to a file or to the panel's own log, not even when reading it fails.

    def _log(self, call, *args):
        try:
            self._json(200, call(*args))
        except LogError as e:
            self._error(e.status, e.message, kind=e.kind)

    def api_logs_open(self, body):
        name = body.get("name") if isinstance(body, dict) else None
        if not isinstance(name, str) or not JOB_NAME_RE.fullmatch(name):
            return self._error(400, BAD_JOB_NAME)
        self._log(self.app.logs.open, name)

    def api_logs_read(self, q):
        self._log(self.app.logs.read, (q.get("id") or [""])[0], _int_arg(q, "after", 0, 0, 2 ** 62))

    def api_logs_close(self, body):
        self._log(self.app.logs.close, body.get("id") if isinstance(body, dict) else None)

    def api_notify_test(self, body):
        """It goes the way of all others, so a shell that shows them has it, too. It is no event: nothing happened."""
        notifier = self.app.notifier
        sent = self.app.collector.tell("测试通知", "这是一条测试通知，通知功能正常。", asked=True)
        self._json(200, {"ok": True, "sent": sent, "method": notifier.method() if notifier else "none"})


GET_ROUTES = {
    "/api/health": Handler.api_health,
    "/api/about": Handler.api_about,
    "/api/snapshot": Handler.api_snapshot,
    "/api/summary": Handler.api_summary,
    "/api/history": Handler.api_history,
    "/api/waits": Handler.api_waits,
    "/api/jobs": Handler.api_jobs,
    "/api/job": Handler.api_job,
    "/api/job/history": Handler.api_job_history,
    "/api/runs": Handler.api_runs,
    "/api/series": Handler.api_series,
    "/api/usage": Handler.api_usage,
    "/api/spot": Handler.api_spot,
    "/api/forecast": Handler.api_forecast,
    "/api/report": Handler.api_report,
    "/api/events": Handler.api_events,
    "/api/messages": Handler.api_messages,
    "/api/pool/history": Handler.api_pool_history,
    "/api/gpu": Handler.api_gpu,
    "/api/gpu/history": Handler.api_gpu_history,
    "/api/gpu/matrix": Handler.api_gpu_matrix,
    "/api/aoss/history": Handler.api_aoss_history,
    "/api/config": Handler.api_config_get,
    "/api/export": Handler.api_export,
    "/api/doctor": Handler.api_doctor,
    "/api/logs/read": Handler.api_logs_read,
}

POST_ROUTES = {
    "/api/config": Handler.api_config_post,
    "/api/launch-link": Handler.api_launch_link,
    "/api/refresh": Handler.api_refresh,
    "/api/notify-test": Handler.api_notify_test,
    "/api/gpu/sample": Handler.api_gpu_sample,
    "/api/aoss/scan": Handler.api_aoss_scan,
    "/api/logs/open": Handler.api_logs_open,
    "/api/logs/close": Handler.api_logs_close,
}


def make_server(app, port, host="127.0.0.1", fallback=True):
    """Bind the server. If ``port`` is taken and ``fallback`` is true, use a random free port;
    otherwise the OSError propagates (an explicitly requested port must not move silently)."""
    try:
        httpd = PanelHTTPServer((host, port), Handler)
    except OSError as e:
        if port == 0 or not fallback:
            raise
        log.warning("port %d unavailable (%s), using a random port", port, e.strerror or e)
        httpd = PanelHTTPServer((host, 0), Handler)
    httpd.app = app
    return httpd
