"""Desktop shell for Windows and Linux: status texts, the tray menu model and the app lifecycle.

The shell runs the backend in its own process (see backend.py), keeps a summary of the
workspace in a tray icon, turns collector events into notifications and opens the panel in
an app window. The texts follow the macOS app (macos/main.swift) so all three look alike."""

import calendar
import collections
import json
import logging
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request

from .. import __version__, paths
from . import autostart, instance, window
from .backend import Backend
from .notifier import ShellNotifier

log = logging.getLogger("scpanel.desktop")

APP_NAME = "SLAI 算力面板"
# Marks a demo copy in its tooltip and window title, as in the macOS app (the server puts the
# same mark into the title of the page, and scpanel/web/js/main.js keeps it).
DEMO_MARK = "（演示数据）"
MenuItem = collections.namedtuple("MenuItem", "kind label action enabled checked default")
SEPARATOR = MenuItem("separator", "", None, False, False, False)

WARN = "⚠︎"  # warning sign drawn as text, as in the macOS menu bar
POLL_SECONDS = 10
TOOLTIP_LIMIT = 127  # Windows keeps 128 UTF-16 units including the terminating NUL
FAILURES_UNRESPONSIVE = 3
READY_TIMEOUT = 20
FIRST_ROUND_TIMEOUT = 90
NOTIFY_TIMEOUT = 15
SHUTDOWN_GRACE = 30
ICON_FILES = {"normal": "tray", "alert": "tray-alert", "error": "tray-error"}
ACTIONS = ("open_panel", "refresh_now", "open_in_browser", "toggle_autostart", "restart_backend",
           "quit")
NO_NOTIFICATIONS_ENV = "SCPANEL_NO_NOTIFICATIONS"


# ------------------------------------------------------------------ status texts

def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def clip(text, limit):
    """First line of ``text``, at most ``limit`` characters (with an ellipsis when cut)."""
    line = next((part for part in str(text or "").split("\n") if part), "")
    return line if len(line) <= limit else line[:limit - 1] + "…"


def utf16_len(text):
    return len(text.encode("utf-16-le")) // 2


def clip_utf16(text, limit):
    """``text`` cut to at most ``limit`` UTF-16 code units, ending in an ellipsis when cut."""
    if utf16_len(text) <= limit:
        return text
    out = []
    used = 1  # the ellipsis
    for ch in text:
        n = utf16_len(ch)
        if used + n > limit:
            break
        out.append(ch)
        used += n
    return "".join(out).rstrip("\n") + "…"


def clock_text(iso):
    """Local wall-clock time "HH:MM:SS" of an ISO UTC time such as "2026-12-07T20:30:00Z"."""
    if not iso:
        return ""
    try:
        t = calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return ""
    return time.strftime("%H:%M:%S", time.localtime(t))


def awaiting_first_round(s):
    """The backend answers before its first collection round is done; counts are zero until then."""
    return (s.get("status") or "") not in ("setup", "error") and not s.get("updated_at")


def never_collected(s):
    """Collection has failed from the start (for example sco missing or not configured)."""
    return s.get("status") == "error" and not s.get("updated_at")


def counts_text(d):
    return "在跑 %d 个任务 / %d 张卡 · 在排队 %d 个 / %d 张" % (
        _int(d.get("running_jobs")), _int(d.get("running_gpus")),
        _int(d.get("queued_jobs")), _int(d.get("queued_gpus")))


def mine_line(s):
    """The "mine" line; the summary has ``"mine": null`` when no account name is set, and
    zeros there would read as "none of my jobs are running"."""
    if isinstance(s.get("mine"), dict):
        return "我的：" + counts_text(s["mine"])
    if "mine" in s and s["mine"] is None:
        return "没有填账号，只显示所有人的"
    return None


def status_title(state, summary, failures):
    """Short status for the tray label, the same as the macOS menu bar title."""
    if state in ("stopped", "starting"):
        return "…"
    if state == "failed":
        return WARN + " 后端出错"
    if summary is None:
        return "…"
    if failures >= FAILURES_UNRESPONSIVE:
        return WARN + " 无响应"
    if awaiting_first_round(summary):
        return "…"
    if never_collected(summary):
        return WARN + " 采集出错"
    title = summary.get("title") or ""
    return WARN + " " + title if _int(summary.get("alerts")) > 0 else title


def status_lines(state, summary, failures, error, demo):
    """The information lines at the top of the tray menu."""
    if state in ("stopped", "starting"):
        return ["正在启动本地服务（演示数据）…" if demo else "正在启动本地服务…"]
    if state == "failed":
        return ["后端出错：" + clip(error or "原因未知", 48), "可以点下面的“重启后端”再试"]
    s = summary
    if s is None:
        return ["正在读取数据…"]
    status = s.get("status") or ""
    head = {"ok": "数据正常", "stale": "数据可能已过期", "error": "取不到活跃任务",
            "setup": "还没有设置工作空间"}.get(status, "状态未知")
    if failures >= FAILURES_UNRESPONSIVE:
        head = "本地服务暂时无响应"
    updated = clock_text(s.get("updated_at"))
    if updated:
        head += " · 更新于 " + updated
    if s.get("demo") is True:
        head += " · 演示数据"
    lines = [head]
    if status == "setup":
        lines.append("打开面板完成首次设置")
        return lines
    if awaiting_first_round(s) and failures < FAILURES_UNRESPONSIVE:
        return ["正在采集第一轮数据（演示数据）…" if demo else "正在采集第一轮数据…"]
    if never_collected(s) and failures < FAILURES_UNRESPONSIVE:
        return ["还没有采集到数据", "打开面板，在“设置 → 自检”里看原因"]
    mine = mine_line(s)
    if mine:
        lines.append(mine)
    if isinstance(s.get("ws"), dict):
        lines.append("所有人：" + counts_text(s["ws"]))
    alerts = _int(s.get("alerts"))
    if alerts > 0:
        lines.append("%s 有 %d 件事要留意，打开面板看" % (WARN, alerts))
    return lines


def tooltip_text(state, summary, failures, error, demo):
    """Hover text of the tray icon. Windows shows no label next to its tray icons, so the
    counts go here; the whole text stays within the Windows limit."""
    lines = [APP_NAME + (DEMO_MARK if demo else "")]
    s = summary
    if state == "failed":
        lines.append("后端出错：" + clip(error or "原因未知", 80))
    elif state != "ready":
        lines.append("正在启动本地服务…")
    elif s is None:
        lines.append("正在读取数据…")
    elif failures >= FAILURES_UNRESPONSIVE:
        lines.append("本地服务暂时无响应")
    elif s.get("status") == "setup":
        lines.append("还没有设置工作空间，打开面板完成首次设置")
    elif awaiting_first_round(s):
        lines.append("正在采集第一轮数据…")
    elif never_collected(s):
        lines.append("还没有采集到数据")
    else:
        mine = mine_line(s)
        if mine:
            lines.append(mine)
        if isinstance(s.get("ws"), dict):
            lines.append("所有人：" + counts_text(s["ws"]))
        alerts = _int(s.get("alerts"))
        if alerts > 0:
            lines.append("%s 有 %d 件事要留意" % (WARN, alerts))
    # Drop whole lines from the end first (keeping the first status line), so a cut rarely
    # leaves half a number.
    while len(lines) > 2 and utf16_len("\n".join(lines)) > TOOLTIP_LIMIT:
        lines.pop()
    return clip_utf16("\n".join(lines), TOOLTIP_LIMIT)


def icon_state_for(state, summary, failures):
    if state == "failed":
        return "error"
    if state != "ready" or summary is None:
        return "normal"
    if failures >= FAILURES_UNRESPONSIVE or never_collected(summary):
        return "error"
    if _int(summary.get("alerts")) > 0:
        return "alert"
    return "normal"


# ------------------------------------------------------------------ helpers

def icons_dir():
    """Directory of the tray and app icons, also inside a PyInstaller bundle."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
    meipass = getattr(sys, "_MEIPASS", None)
    if not os.path.isdir(here) and meipass:
        return os.path.join(meipass, "scpanel", "desktop", "icons")
    return here


def shell_base(data_dir, demo):
    base = paths.data_dir(data_dir)
    return paths.demo_dir(base) if demo else base


def notifications_disabled():
    return os.environ.get(NO_NOTIFICATIONS_ENV) == "1"


def _interactive():
    stream = sys.stdout
    try:
        return stream is not None and stream.isatty()
    except (AttributeError, ValueError):
        return False


def _stderr_tty():
    try:
        return sys.stderr is not None and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


def _say(text, err=False):
    stream = sys.stderr if err else sys.stdout
    if stream is None:
        return
    try:
        stream.write(text + "\n")
        stream.flush()
    except (OSError, ValueError):
        pass


def platform_notify(title, body, icon_png, platform=None):
    """Show a notification without a tray (Linux notify-send, else ``notify.Notifier``)."""
    if notifications_disabled():
        log.info("notification not shown (%s=1)", NO_NOTIFICATIONS_ENV)
        return False
    p = platform or sys.platform
    if p.startswith("linux"):
        try:
            from . import linux
        except ImportError:
            linux = None
        if linux is not None:
            return bool(linux.send_notification(title, body, icon_png))
    from ..notify import Notifier
    return Notifier(platform=p).send(title, body)


class HeadlessTray:
    """No tray icon (no desktop session, or no tray support): the app runs in the background
    and is reached through a second launch, ``app --quit`` or notifications."""

    name = "headless"

    def __init__(self, shell):
        self.shell = shell
        self.title = None
        self._stop = threading.Event()

    def run(self):
        # Short waits keep the main thread responsive to signals and Ctrl-C.
        while not self._stop.wait(0.5):
            pass

    def refresh(self):
        self.title = self.shell.title()

    def notify(self, title, body):
        return platform_notify(title, body, self.shell.icon_path(kind="png"))

    def stop(self):
        self._stop.set()


def create_tray(shell, platform=None):
    """The platform's tray, or a HeadlessTray when it is not available."""
    p = platform or sys.platform
    tray = None
    try:
        if p == "win32":
            from . import win32
            tray = win32.create_tray(shell)
        elif p.startswith("linux"):
            from . import linux
            tray = linux.create_tray(shell)
    except Exception:
        log.exception("tray icon unavailable")
        tray = None
    return tray if tray is not None else HeadlessTray(shell)


def _http_get(url, token=None, timeout=15):
    """(status, body) of a GET, never through a proxy."""
    from ..server import TOKEN_HEADER
    req = urllib.request.Request(url, headers={TOKEN_HEADER: token} if token else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read()
        finally:
            e.close()


# -------------------------------------------------------------------- shell

class Shell:
    """Controller between the backend and the tray. Tray callbacks may come from any thread."""

    def __init__(self, args, backend=None, tray_factory=None, open_window=None, find_browser=None):
        self.args = args
        self.demo = bool(getattr(args, "demo", False))
        self.data_dir = getattr(args, "data_dir", None)
        self.self_test_path = getattr(args, "self_test", None)
        # A self-test never opens a window.
        self.background = bool(getattr(args, "background", False)) or bool(self.self_test_path)
        self.base = shell_base(self.data_dir, self.demo)
        self.icons_dir = icons_dir()
        self.notifier = ShellNotifier(self.deliver, start=False)
        self.backend = backend or Backend(self.data_dir, self.demo, self.notifier,
                                          log_to_stderr=_stderr_tty())
        self.tray = None
        self._tray_factory = tray_factory or create_tray
        self._open_window = open_window or window.open_app_window
        # Browser processes started for this copy's window profile: only their windows are
        # raised by "open panel" (see window.BrowserProcesses).
        self._browsers = window.BrowserProcesses()
        self._find_browser = find_browser or window.find_browser
        self._lock = threading.RLock()
        self._backend_ops = threading.Lock()
        self._summary = None
        self._failures = 0
        self._quitting = threading.Event()
        self._finished = threading.Event()
        self._poke = threading.Event()
        self._open_when_ready = False
        self._window_port = None
        self._instance = None
        self._mutex = None
        self._last_view = None
        self._threads = []
        self._checks = None
        self._browser_name = None

    # ------------------------------------------------------------ state for the tray

    def _view(self):
        with self._lock:
            return self.backend.state, self._summary, self._failures, self.backend.error

    def title(self):
        state, summary, failures, _ = self._view()
        return status_title(state, summary, failures)

    def tooltip(self):
        state, summary, failures, error = self._view()
        return tooltip_text(state, summary, failures, error, self.demo)

    def icon_state(self):
        state, summary, failures, _ = self._view()
        return icon_state_for(state, summary, failures)

    def icon_path(self, state=None, kind="ico"):
        return os.path.join(self.icons_dir, "%s.%s" % (ICON_FILES[state or self.icon_state()], kind))

    def autostart_supported(self):
        return autostart.supported(self.demo)

    def window_title(self):
        """Title of this copy's panel window (the page adds its tab in front)."""
        return APP_NAME + (DEMO_MARK if self.demo else "")

    def menu(self):
        state, summary, failures, error = self._view()
        items = [MenuItem("info", line, None, False, False, False)
                 for line in status_lines(state, summary, failures, error, self.demo)]
        ready = state == "ready"
        can_autostart = self.autostart_supported()
        items += [
            SEPARATOR,
            MenuItem("action", "打开面板", "open_panel", True, False, True),
            MenuItem("action", "立即刷新", "refresh_now", ready, False, False),
            MenuItem("action", "在浏览器中打开", "open_in_browser", ready, False, False),
            SEPARATOR,
            MenuItem("action", "开机自动启动", "toggle_autostart", can_autostart,
                     can_autostart and autostart.is_enabled(), False),
            MenuItem("action", "重启后端", "restart_backend", True, False, False),
            SEPARATOR,
            MenuItem("action", "退出 " + APP_NAME, "quit", True, False, False),
        ]
        return items

    # ------------------------------------------------------------ actions

    def _spawn(self, fn, name):
        t = threading.Thread(target=self._guarded, args=(fn,), name=name, daemon=True)
        t.start()
        return t

    @staticmethod
    def _guarded(fn):
        try:
            fn()
        except Exception:
            log.exception("%s failed", getattr(fn, "__name__", "action"))

    def invoke(self, action_name):
        if action_name not in ACTIONS:
            log.warning("unknown menu action %r ignored", action_name)
            return
        getattr(self, action_name)()

    def open_panel(self):
        self._spawn(self._open_panel, "open-panel")

    def _open_panel(self):
        if self._quitting.is_set():
            return
        if self.self_test_path:
            log.info("self-test: not opening a window")
            return
        b = self.backend
        if b.state in ("stopped", "starting"):
            self._open_when_ready = True
            return
        if b.state == "failed":
            self.deliver(APP_NAME, "后端出错：%s。可以在托盘菜单里点“重启后端”再试。"
                         % clip(b.error or "原因未知", 60))
            return
        url = b.panel_url()
        if not url:
            return
        port = b.port
        how = self._open_window(url, paths.webview_dir(b.base or self.base),
                                focus_existing=port == self._window_port,
                                title=self.window_title(), owned=self._browsers)
        self._window_port = port
        log.info("panel shown (%s)", how)

    def refresh_now(self):
        if self.backend.state == "ready":
            self._spawn(self._refresh, "refresh")

    def _refresh(self):
        self.backend.refresh()
        # A collection round takes a few seconds; look again when it is likely done.
        self._poke_later(2.5)
        self._poke_later(8)

    def open_in_browser(self):
        self._spawn(self._open_in_browser, "open-browser")

    def _open_in_browser(self):
        url = self.backend.browser_url()
        if url:
            window.open_in_browser(url)

    def toggle_autostart(self):
        self._spawn(self._toggle_autostart, "autostart")

    def _toggle_autostart(self):
        if self.self_test_path or not self.autostart_supported():
            return
        target = not autostart.is_enabled()
        try:
            autostart.set_enabled(target, data_dir=autostart_data_dir(self.args))
        except autostart.AutostartError as e:
            self.deliver("无法更改开机自动启动", str(e))
        self._update_tray(force=True)

    def restart_backend(self):
        self._spawn(self._restart_backend, "restart-backend")

    def _restart_backend(self):
        if not self._backend_ops.acquire(blocking=False):
            log.info("backend restart already in progress")
            return
        try:
            if self._quitting.is_set():
                return
            log.info("restarting the backend")
            with self._lock:
                self._summary = None
                self._failures = 0
            self.backend.stop()
            self._update_tray(force=True)
            self.backend.start()
        finally:
            self._backend_ops.release()
        self._after_start()

    def quit(self):
        if self._quitting.is_set():
            return
        log.info("quitting")
        self._quitting.set()
        self._poke.set()
        self._last_words()
        tray = self.tray
        if tray is not None:
            tray.stop()

    def _last_words(self):
        """Show what the collector has held back so far, while there still is a tray that can."""
        try:
            collector = getattr(self.backend, "collector", None)
            if collector is not None:
                collector.last_words()
            self.notifier.flush()
        except Exception:
            log.exception("cannot tell what was held back")

    def notification_clicked(self):
        self.open_panel()

    def deliver(self, title, body):
        """Show one notification: through the tray, else (Linux) notify-send."""
        if notifications_disabled():
            log.info("notification not shown (%s=1)", NO_NOTIFICATIONS_ENV)
            return False
        tray = self.tray
        ok = False
        if tray is not None:
            try:
                ok = bool(tray.notify(title, body))
            except Exception:
                log.exception("tray notification failed")
        if not ok and sys.platform.startswith("linux") and not isinstance(tray, HeadlessTray):
            try:
                from . import linux
                ok = bool(linux.send_notification(title, body, self.icon_path(kind="png")))
            except Exception:
                log.exception("notification fallback failed")
        return ok

    # ------------------------------------------------------------ status polling

    def _poke_later(self, delay):
        t = threading.Timer(delay, self._poke.set)
        t.daemon = True
        t.start()

    def poll(self):
        """Read the summary once and update the tray."""
        b = self.backend
        # The check outside the lock is only a cheap filter: during "restart backend" the
        # server thread is already gone while the state still reads "ready". fail_if_dead
        # decides under the backend's lock, where stop() and start() cannot be half done.
        if b.state == "ready" and not b.alive() and not self._quitting.is_set():
            if b.fail_if_dead("本地网页服务意外停止"):
                log.error("the panel server thread has exited")
                self.notifier.send(APP_NAME + (DEMO_MARK if self.demo else "") + "：后端已退出",
                                   "托盘里的数据已停止更新。可在托盘图标的菜单里点“重启后端”。")
        summary, ok = None, False
        if b.state == "ready":
            try:
                summary = b.summary()
                ok = summary is not None
            except Exception as e:
                log.debug("summary failed: %s", e)
        with self._lock:
            if b.state != "ready":
                self._summary, self._failures = None, 0
            elif ok:
                self._summary, self._failures = summary, 0
            else:
                self._failures += 1
                if self._failures == 1 or self._failures % 10 == 0:
                    log.warning("summary unavailable (%d in a row)", self._failures)
        self._update_tray()

    def _update_tray(self, force=False):
        view = (self.title(), self.tooltip(), self.icon_state(), tuple(self.menu()))
        with self._lock:
            if not force and view == self._last_view:
                return
            if self._last_view is None or view[0] != self._last_view[0]:
                log.info("status: %s", view[0])
            self._last_view = view
        tray = self.tray
        # After quit() the tray may already be torn down; leave it alone then.
        if tray is not None and not self._quitting.is_set():
            try:
                tray.refresh()
            except Exception:
                log.exception("tray refresh failed")

    def _poll_loop(self):
        while not self._quitting.is_set():
            try:
                self.poll()
            except Exception:
                log.exception("status update failed")
            self._poke.wait(POLL_SECONDS)
            self._poke.clear()

    # ------------------------------------------------------------ backend lifecycle

    def _start_backend(self):
        with self._backend_ops:
            if self._quitting.is_set():
                return
            self.backend.start()
        self._after_start()

    def _after_start(self):
        b = self.backend
        if b.state == "failed":
            log.error("backend failed: %s", b.error)
        self._poke.set()
        self._poke_later(3)
        # Someone is waiting for the window. When the backend failed instead, opening the
        # panel shows the reason in a notification; a tray icon alone is easy to miss.
        if b.state in ("ready", "failed") and self._open_when_ready and not self._quitting.is_set():
            self._open_when_ready = False
            self._open_panel()

    def _on_control(self, cmd):
        if cmd == "show":
            self.open_panel()
        elif cmd == "quit":
            self.quit()

    # ------------------------------------------------------------ run

    def _install_signals(self):
        if os.name == "nt" or threading.current_thread() is not threading.main_thread():
            return {}
        old = {}
        for name in ("SIGINT", "SIGTERM", "SIGHUP"):
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            # A signal ignored when the app started stays ignored: nohup ignores SIGHUP so
            # the app outlives its terminal, and a shell starting it with & ignores SIGINT.
            if signal.getsignal(sig) is signal.SIG_IGN:
                continue
            old[sig] = signal.signal(sig, lambda *_: self.quit())
        return old

    @staticmethod
    def _restore_signals(old):
        for sig, handler in old.items():
            try:
                signal.signal(sig, handler)
            except (OSError, ValueError, TypeError):
                pass

    def _hand_over(self):
        """Another copy holds the lock: ask it to show its window (or to quit)."""
        if self.self_test_path:
            self._checks = [{"name": "instance", "ok": False, "required": True,
                             "detail": "同一数据目录里已经有一份在运行，自检需要单独的数据目录"}]
            return self._write_self_test()
        quitting = bool(getattr(self.args, "quit", False))
        cmd = "quit" if quitting else "show"
        if not quitting and os.name == "nt":
            _allow_foreground(instance.read_state(self.base))
        ok, reason = False, ""
        for _ in range(3):
            ok, reason = instance.send_command(self.base, cmd)
            if ok:
                break
            time.sleep(1)  # the other copy may still be writing its contact file
        if not ok:
            log.warning("could not reach the running copy: %s", reason)
            _say("无法联系正在运行的%s：%s" % (APP_NAME, reason), err=True)
            return 1
        if quitting:
            if instance.wait_released(self.base, timeout=20):
                _say("%s已退出。" % APP_NAME)
            else:
                _say("已请求%s退出，但它还没有结束。" % APP_NAME, err=True)
                return 1
        else:
            log.info("handed over to the running copy")
        return 0

    def run(self):
        """Run the app until it quits; returns the exit status."""
        _setup_logging(self.base)
        log.info("desktop shell %s starting (demo=%s, platform=%s)", __version__, self.demo,
                 sys.platform)
        try:
            self._instance = instance.acquire(self.base, self._on_control)
        except OSError as e:
            log.exception("cannot take the instance lock")
            _say("无法使用数据目录 %s：%s" % (self.base, e.strerror or e), err=True)
            return 1
        if self._instance is None:
            return self._hand_over()
        if getattr(self.args, "quit", False):
            self._instance.release()
            _say("%s没有在运行。" % APP_NAME)
            return 0
        if os.name == "nt":
            try:
                from . import win32
                self._mutex = win32.acquire_app_mutex(self.demo)
            except Exception:
                log.exception("cannot create the application mutex")
        self.tray = self._tray_factory(self)
        log.info("tray: %s", self.tray.name)
        self.notifier.start()
        old_signals = self._install_signals()
        self._open_when_ready = not self.background
        self._threads = [self._spawn(self._start_backend, "backend-start"),
                         self._spawn(self._poll_loop, "status-poll")]
        if self.self_test_path:
            self._threads.append(self._spawn(self._run_self_test, "self-test"))
        elif self.tray.name == "headless" and _interactive():
            _say("没有可用的系统托盘，%s在后台运行。再次启动会打开面板；按 Ctrl-C 或运行 "
                 "`app --quit` 退出。" % APP_NAME)
        try:
            self._run_tray()
        finally:
            self.quit()
            self._shutdown()
            self._restore_signals(old_signals)
        if self.self_test_path:
            return self._write_self_test()
        return 0

    def _run_tray(self):
        while True:
            if self._quitting.is_set():
                return  # quit before the tray got going (e.g. a signal during start-up)
            try:
                self.tray.run()
                return
            except KeyboardInterrupt:
                return
            except Exception:
                log.exception("tray stopped with an error")
                if self._quitting.is_set() or isinstance(self.tray, HeadlessTray):
                    return
                # Keep the app (and its notifications) alive without the icon.
                self.tray = HeadlessTray(self)

    def _shutdown(self):
        self._quitting.set()
        self._poke.set()
        with self._backend_ops:
            self.backend.stop()
        self.notifier.close()  # after the backend: a round that was still going on may have had something to say
        for t in self._threads:
            if t is not threading.current_thread() and t.name != "self-test":
                t.join(timeout=2)
        if self._instance is not None:
            self._instance.release()
        self._finished.set()
        log.info("desktop shell stopped")

    # ------------------------------------------------------------ self-test

    def _run_self_test(self):
        checks = []

        def check(name, ok, detail, required=True):
            checks.append({"name": name, "ok": bool(ok), "required": required, "detail": detail})
            log.info("self-test %s: %s (%s)", name, "ok" if ok else "FAILED", detail)

        try:
            self._self_test_steps(check)
        except Exception as e:
            log.exception("self-test aborted")
            check("self_test", False, "自检中途出错：%s" % e)
        self._checks = checks
        self.quit()
        if not self._finished.wait(SHUTDOWN_GRACE):
            # The tray did not stop; report and leave rather than hang a CI job.
            checks.append({"name": "shutdown", "ok": False, "required": True,
                           "detail": "%d 秒内没有退出" % SHUTDOWN_GRACE})
            self._write_self_test(final=False)
            logging.shutdown()
            os._exit(1)

    def _self_test_steps(self, check):
        b = self.backend
        deadline = time.time() + READY_TIMEOUT
        while b.state in ("stopped", "starting") and time.time() < deadline:
            if self._quitting.is_set():
                check("backend", False, "自检被中断")
                return
            time.sleep(0.2)
        ready = b.state == "ready"
        check("backend", ready, "端口 %s" % b.port if ready else (b.error or "%d 秒内没有就绪" % READY_TIMEOUT))
        if ready:
            self._self_test_http(check, b)
        browser = self._find_browser()
        self._browser_name = browser.name if browser else None
        check("browser", True, "%s（%s）" % (browser.name, browser.exe) if browser
              else "没有找到 Edge/Chrome，将改用默认浏览器", required=False)
        if self.autostart_supported():
            detail = "已开启" if autostart.is_enabled() else "未开启"
        else:
            detail = "演示模式或当前系统不支持"
        check("autostart", True, detail, required=False)

    def _self_test_http(self, check, b):
        root = "http://127.0.0.1:%d" % b.port
        token = b.app.token
        status, body = _http_get(root + "/api/health")
        try:
            healthy = status == 200 and json.loads(body.decode("utf-8")).get("ok") is True
        except ValueError:
            healthy = False
        check("health", healthy, "HTTP %s" % status)
        status, body = _http_get(root + "/api/summary", token)
        try:
            summary = json.loads(body.decode("utf-8")) if status == 200 else None
        except ValueError:
            summary = None
        check("summary", isinstance(summary, dict) and "status" in summary, "HTTP %s" % status)

        deadline = time.time() + FIRST_ROUND_TIMEOUT
        while isinstance(summary, dict) and not summary.get("updated_at") and time.time() < deadline:
            if self._quitting.is_set():
                break
            time.sleep(1)
            status, body = _http_get(root + "/api/summary", token)
            try:
                summary = json.loads(body.decode("utf-8")) if status == 200 else summary
            except ValueError:
                pass
        done = isinstance(summary, dict) and bool(summary.get("updated_at"))
        check("first_round", done, "状态 %s，标题 %s" % (summary.get("status"), summary.get("title"))
              if done else "%d 秒内没有完成第一轮采集" % FIRST_ROUND_TIMEOUT)

        self.poll()
        try:
            self.tray.refresh()
            check("tray_refresh", True, "%s：%s" % (self.tray.name, self.title()))
        except Exception as e:
            check("tray_refresh", False, "托盘刷新出错：%s" % e)

        result = []
        t = threading.Thread(target=lambda: result.append(self.tray.notify("自检", "SLAI 算力面板自检通知")),
                             name="self-test-notify", daemon=True)
        t.start()
        t.join(NOTIFY_TIMEOUT)
        sent = bool(result and result[0])
        # Without a tray the notification depends on the desktop session, so it is reported
        # but does not fail the self-test.
        if sent:
            detail = "已发出"
        elif t.is_alive():
            detail = "没有发出（%d 秒内没有返回）" % NOTIFY_TIMEOUT
        elif notifications_disabled():
            detail = "没有发出（%s=1）" % NO_NOTIFICATIONS_ENV
        else:
            detail = "没有发出（没有可用的通知方式）"
        check("notify", sent, detail, required=self.tray.name != "headless")

        url = b.panel_url()
        filled = ('content="%s"' % token).encode("utf-8")
        status1, body1 = _http_get(url)
        status2, body2 = _http_get(url)
        ok = (token not in url and status1 == 200 and filled in body1
              and token.encode("utf-8") not in body2)
        check("launch_code", ok, "第一次 HTTP %s%s，第二次 HTTP %s%s" % (
            status1, "（含令牌）" if filled in body1 else "（不含令牌）",
            status2, "（含令牌）" if token.encode("utf-8") in body2 else "（不含令牌）"))

    def _write_self_test(self, final=True):
        checks = list(self._checks or [{"name": "self_test", "ok": False, "required": True,
                                         "detail": "自检没有完成"}])
        if final and self._instance is not None:
            stopped = self.backend.state == "stopped"
            checks.append({"name": "shutdown", "ok": stopped, "required": True,
                           "detail": "后端已停止" if stopped else "后端状态 %s" % self.backend.state})
        ok = all(c["ok"] for c in checks if c.get("required", True))
        result = {"ok": ok, "tray": self.tray.name if self.tray is not None else None,
                  "browser": self._browser_name, "checks": checks}
        path = os.path.abspath(self.self_test_path)
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
                f.write("\n")
        except OSError as e:
            _say("无法写入自检结果 %s：%s" % (path, e.strerror or e), err=True)
            return 1
        failed = [c["name"] for c in checks if c.get("required", True) and not c["ok"]]
        _say("自检通过。" if ok else "自检未通过：%s" % "、".join(failed))
        return 0 if ok else 1


def _allow_foreground(state):
    """Windows only lets the process the user is working with raise a window; pass that
    right on to the running copy before asking it to show the panel."""
    if not state or not isinstance(state.get("pid"), int):
        return
    try:
        from . import win32
        win32.allow_set_foreground(state["pid"])
    except Exception:
        log.debug("could not pass on the foreground right", exc_info=True)


def _setup_logging(base):
    """Log to the data directory from the start; the backend sets up the same file again."""
    try:
        from .. import runtime
        paths.ensure_dir(base)
        runtime.setup_logging(paths.log_path(base), _stderr_tty())
    except Exception:
        pass  # the backend reports a data directory it cannot use


def autostart_data_dir(args):
    """The data directory to pass to the login item, when it is not the default one."""
    if getattr(args, "data_dir", None) or os.environ.get("SCPANEL_HOME"):
        return paths.data_dir(getattr(args, "data_dir", None))
    return None


REFRESH_MESSAGES = {
    "missing": "没有开机自动启动项，无需更新。",
    "disabled": "开机自动启动项已被关闭，保持不变。",
    "current": "开机自动启动项仍然有效，无需更新。",
    "updated": "已更新开机自动启动项。",
}


def autostart_command(args):
    mode = args.autostart
    demo = bool(getattr(args, "demo", False))
    if not autostart.supported(demo):
        _say("演示模式不设置开机自动启动。" if demo else "开机自动启动只支持 Windows 和 Linux。",
             err=True)
        return 1
    if mode == "refresh":
        # Run by install.sh after an update: only an entry whose program is gone, or one that
        # starts the app from a source checkout, is rewritten, keeping its own --data-dir, so
        # the user's choices survive (see autostart.refresh). --data-dir given here is not
        # used for that reason.
        try:
            result = autostart.refresh()
        except autostart.AutostartError as e:
            _say(str(e), err=True)
            return 1
        _say(REFRESH_MESSAGES[result])
        return 0
    on = mode == "on"
    try:
        autostart.set_enabled(on, data_dir=autostart_data_dir(args))
    except autostart.AutostartError as e:
        _say(str(e), err=True)
        return 1
    _say("已开启开机自动启动。" if on else "已关闭开机自动启动。")
    return 0


def main(args):
    if getattr(args, "autostart", None):
        return autostart_command(args)
    return Shell(args).run()
