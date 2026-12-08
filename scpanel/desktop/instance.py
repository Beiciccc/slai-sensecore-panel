"""One running copy per data directory, plus a local control channel for later launches.

A second launch cannot take the lock; it reads the port and secret the first copy wrote
to ``desktop.json`` and asks it over 127.0.0.1 to show its window (or to quit)."""

import hmac
import json
import logging
import os
import secrets
import socket
import tempfile
import threading
import time

from .. import paths

log = logging.getLogger("scpanel.desktop")

COMMANDS = ("show", "quit")
MAX_LINE = 4096
CONN_TIMEOUT = 5.0


def _lock_file(f):
    """Take an exclusive, non-blocking lock on the open file ``f``; False if it is held."""
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock_file(f):
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _write_private_json(path, obj):
    """Write ``obj`` to ``path`` atomically, readable only by the owner."""
    fd, tmp = tempfile.mkstemp(prefix=".desktop-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        if os.name == "posix":
            os.chmod(tmp, 0o600)  # mkstemp already uses 0600; keep it explicit
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_state(base):
    try:
        with open(paths.desktop_state_path(base), "r", encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or not isinstance(state.get("port"), int):
        return None
    if not isinstance(state.get("secret"), str):
        return None
    return state


class Instance:
    """The lock and control socket of the running copy."""

    def __init__(self, base, lock, on_command=None):
        self.base = base
        self._lock = lock
        self.on_command = on_command
        self.secret = secrets.token_urlsafe(24)
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if os.name == "nt":
            # Without this another program could bind the same port on Windows.
            self._sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self._sock.settimeout(0.5)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, name="control", daemon=True)
        self._thread.start()
        try:
            _write_private_json(paths.desktop_state_path(base),
                                {"pid": os.getpid(), "port": self.port, "secret": self.secret})
        except BaseException:
            self._stop.set()
            self._sock.close()
            raise

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                continue
            threading.Thread(target=self._handle, args=(conn, addr), name="control-conn",
                             daemon=True).start()

    def _handle(self, conn, addr):
        cmd = None
        try:
            conn.settimeout(CONN_TIMEOUT)
            if addr[0] != "127.0.0.1":
                return
            data = b""
            while b"\n" not in data and len(data) < MAX_LINE:
                chunk = conn.recv(1024)
                if not chunk:
                    break
                data += chunk
            try:
                req = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                req = None
            secret = req.get("secret") if isinstance(req, dict) else None
            ok = (isinstance(secret, str)
                  and hmac.compare_digest(secret.encode("utf-8"), self.secret.encode("utf-8"))
                  and req.get("cmd") in COMMANDS)
            if ok:
                cmd = req["cmd"]
            else:
                log.warning("control request rejected")
            conn.sendall((json.dumps({"ok": bool(ok)}) + "\n").encode("utf-8"))
        except OSError as e:
            log.warning("control connection failed: %s", e)
        finally:
            try:
                conn.close()
            except OSError:
                pass
        if cmd and self.on_command is not None and not self._stop.is_set():
            log.info("control command: %s", cmd)
            threading.Thread(target=self.on_command, args=(cmd,), name="control-" + cmd,
                             daemon=True).start()

    def release(self):
        """Close the channel, remove the state file and drop the lock. Safe to call twice."""
        if self._stop.is_set():
            return
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        state = read_state(self.base)
        if state is not None and state.get("secret") == self.secret:
            try:
                os.remove(paths.desktop_state_path(self.base))
            except OSError:
                pass
        _unlock_file(self._lock)
        try:
            self._lock.close()
        except OSError:
            pass


def acquire(base, on_command=None):
    """Take the lock for ``base`` and open the control channel; None if another copy holds it."""
    paths.ensure_dir(base)
    f = open(paths.desktop_lock_path(base), "a+b")
    if not _lock_file(f):
        f.close()
        return None
    try:
        return Instance(base, f, on_command)
    except BaseException:
        _unlock_file(f)
        f.close()
        raise


def is_running(base):
    """True while some copy holds the lock for ``base``."""
    path = paths.desktop_lock_path(base)
    if not os.path.exists(path):
        return False
    try:
        f = open(path, "a+b")
    except OSError:
        return False
    try:
        if _lock_file(f):
            _unlock_file(f)
            return False
        return True
    finally:
        f.close()


def wait_released(base, timeout=20.0, interval=0.25):
    """Wait until no copy holds the lock for ``base``; True if that happened in time."""
    deadline = time.monotonic() + timeout
    while is_running(base):
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True


def send_command(base, cmd, timeout=CONN_TIMEOUT):
    """Send ``cmd`` to the running copy. Returns (ok, reason) with a readable reason on failure."""
    state = read_state(base)
    if state is None:
        return False, "找不到正在运行的那份的联系信息（%s）" % paths.desktop_state_path(base)
    try:
        with socket.create_connection(("127.0.0.1", state["port"]), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall((json.dumps({"secret": state["secret"], "cmd": cmd}) + "\n").encode("utf-8"))
            data = b""
            while b"\n" not in data and len(data) < MAX_LINE:
                chunk = s.recv(1024)
                if not chunk:
                    break
                data += chunk
    except OSError as e:
        return False, "无法连接正在运行的那份：%s" % (e.strerror or e)
    try:
        reply = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False, "正在运行的那份没有正确回应"
    if isinstance(reply, dict) and reply.get("ok") is True:
        return True, ""
    return False, "正在运行的那份拒绝了请求"


def contact(base, cmd, timeout=CONN_TIMEOUT):
    ok, reason = send_command(base, cmd, timeout)
    if not ok:
        log.warning("could not reach the running copy: %s", reason)
    return ok
