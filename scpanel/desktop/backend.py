"""The panel backend inside the desktop app's own process: server thread plus collector."""

import argparse
import logging
import secrets
import threading

log = logging.getLogger("scpanel.desktop")

SHUTDOWN_WAIT = 5.0


class Backend:
    """Start, stop and restart the HTTP server and collector.

    ``state`` is "stopped", "starting", "ready" or "failed"; when failed, ``error`` says
    why in words for the tray menu."""

    def __init__(self, data_dir=None, demo=False, notifier=None, log_to_stderr=False):
        self.data_dir = data_dir
        self.demo = demo
        self.notifier = notifier
        self.log_to_stderr = log_to_stderr
        self.state = "stopped"
        self.error = None
        self.base = None
        self.app = None
        self.httpd = None
        self.collector = None
        self.store = None
        self.generation = 0
        # Kept across restarts together with the cookie secret while the port stays the same:
        # an open panel window holds the token (and the cookie) and keeps working, reloads
        # included, after "restart backend". When the restart lands on another port both are
        # renewed (see start).
        self.token = secrets.token_urlsafe(24)
        self._cookie_secret = None
        self._last_port = 0
        self._thread = None
        self._lock = threading.RLock()

    @property
    def port(self):
        httpd = self.httpd
        return httpd.server_address[1] if httpd is not None else None

    def start(self):
        """Build and start everything; returns True when ready. Failures end in state "failed"."""
        from .. import runtime
        from ..server import PanelApp, make_server
        with self._lock:
            if self.state == "ready":
                return True
            self.state = "starting"
            self.error = None
            self.generation += 1
            args = argparse.Namespace(data_dir=self.data_dir, demo=self.demo)
            try:
                base, cfg_store, store, sco, notifier, collector = runtime.build(
                    args, log_to_stderr=self.log_to_stderr, notifier=self.notifier)
            except Exception as e:
                log.exception("backend setup failed")
                return self._failed("无法打开数据目录或数据库：%s" % _reason(e))
            self.base, self.store, self.collector = base, store, collector
            app = PanelApp(cfg_store, store, collector, sco, notifier, data_dir=base, demo=self.demo,
                           token=self.token)
            if self._cookie_secret is None:
                self._cookie_secret = app.cookie_secret
            app.cookie_secret = self._cookie_secret
            try:
                httpd = make_server(app, self._last_port, fallback=True)
            except OSError as e:
                log.exception("cannot bind the local server")
                self._release()
                return self._failed("无法在本机启动网页服务：%s" % _reason(e))
            port = httpd.server_address[1]
            if self._last_port and port != self._last_port:
                # An open window can no longer reach the backend anyway: its origin, cookie
                # and stored token belong to the old port. But it keeps sending the token
                # there, so whoever binds that port next would receive it; the cookie secret
                # works on any port of 127.0.0.1 under the new cookie name. Renew both.
                log.info("backend moved from port %d to %d; renewing the token", self._last_port, port)
                self.token = app.token = secrets.token_urlsafe(24)
                self._cookie_secret = app.cookie_secret = secrets.token_urlsafe(24)
            app.port = port
            self._last_port = app.port
            self.app, self.httpd = app, httpd
            self._thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.5},
                                            name="panel-server", daemon=True)
            self._thread.start()
            collector.start()
            self.state = "ready"
            log.info("backend ready on 127.0.0.1:%d (demo=%s)", app.port, self.demo)
            return True

    def _failed(self, message):
        self.state = "failed"
        self.error = message
        return False

    def _release(self):
        """Stop and close whatever exists; leaves every reference cleared."""
        httpd, thread, collector, store = self.httpd, self._thread, self.collector, self.store
        app, self.app = self.app, None
        self.httpd = self._thread = self.collector = self.store = None
        if app is not None:
            app.close()
        if httpd is not None and thread is not None and thread.is_alive():
            # shutdown() waits for serve_forever to notice; never call it without a loop
            # running (it would block forever), and never wait without a limit.
            t = threading.Thread(target=httpd.shutdown, name="server-shutdown", daemon=True)
            t.start()
            t.join(SHUTDOWN_WAIT)
        if collector is not None:
            try:
                collector.stop()
            except Exception:
                log.exception("collector did not stop cleanly")
        if httpd is not None:
            try:
                httpd.server_close()
            except OSError:
                pass
        if thread is not None:
            thread.join(SHUTDOWN_WAIT)
        if store is not None:
            try:
                store.close()
            except Exception:
                log.exception("database did not close cleanly")

    def stop(self):
        """Stop the server and collector and close the database. Safe to call repeatedly."""
        with self._lock:
            self._release()
            if self.state != "stopped":
                log.info("backend stopped")
            self.state = "stopped"
            self.error = None

    def restart(self):
        with self._lock:
            self.stop()
            return self.start()

    def fail(self, message):
        """Mark the backend failed and clean up."""
        with self._lock:
            self._release()
            self._failed(message)

    def fail_if_dead(self, message):
        """Mark the backend failed if its server thread has died; returns whether it did.

        Decided under the lock, so it cannot mistake a backend that stop() or start() is
        working on for a dead one: stop() sets the state to "stopped" before it lets go of
        the lock, and start() starts the thread before it sets "ready". Seen under the lock,
        "ready" without a live thread can only mean the thread really exited."""
        with self._lock:
            if self.state != "ready" or self.alive():
                return False
            self._release()
            self._failed(message)
            return True

    def alive(self):
        thread = self._thread
        return thread is not None and thread.is_alive()

    def summary(self):
        """The menu bar summary (``server.build_summary``), or None when not ready."""
        from ..server import build_summary
        collector = self.collector
        if self.state != "ready" or collector is None:
            return None
        return build_summary(collector.snapshot())

    def refresh(self):
        collector = self.collector
        if self.state == "ready" and collector is not None:
            collector.wake()

    def panel_url(self):
        """Link with a fresh one-time code; None when not ready."""
        app = self.app
        if self.state != "ready" or app is None:
            return None
        return app.launch_url()

    def browser_url(self):
        return self.panel_url()


def _reason(e):
    return getattr(e, "strerror", None) or str(e) or e.__class__.__name__
