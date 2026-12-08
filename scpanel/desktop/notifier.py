"""Notifier handed to the collector by the desktop shell: queues events and shows them in batches."""

import logging
import threading

log = logging.getLogger("scpanel.desktop")

BATCH_SECONDS = 2.0
MAX_PER_BATCH = 4
DEMO_PREFIX = "（演示）"


def batch(items, limit=MAX_PER_BATCH):
    """The notifications to show for ``items`` (a list of (title, body)).

    A burst (for example many jobs finishing in one collection round) would bury the
    desktop under bubbles, so past ``limit`` only the first few are shown, followed by
    one summary notification."""
    if len(items) <= limit:
        return list(items)
    head = list(items[:limit - 1])
    head.append(("另有 %d 条新事件" % (len(items) - len(head)), "打开面板查看事件列表"))
    return head


class ShellNotifier:
    """Same interface as ``notify.Notifier``; ``deliver(title, body)`` shows one notification.

    ``send`` only queues, so the collector thread never waits on the tray or on a
    notification daemon."""

    def __init__(self, deliver, demo=False, interval=BATCH_SECONDS, start=True):
        self._deliver = deliver
        self.demo = demo
        self.interval = interval
        self._pending = []
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._thread = None
        if start:
            self.start()

    def start(self):
        """Start the delivery thread (once)."""
        if self._thread is None and not self._closed.is_set():
            self._thread = threading.Thread(target=self._loop, name="shell-notify", daemon=True)
            self._thread.start()

    def method(self):
        return "desktop-shell"

    def send(self, title, body):
        if self._closed.is_set():
            return False
        with self._lock:
            self._pending.append((str(title or ""), str(body or "")))
        return True

    def pending(self):
        with self._lock:
            return len(self._pending)

    def flush(self):
        """Deliver what is queued now; returns the (title, body) pairs that were handed over."""
        with self._lock:
            items, self._pending = self._pending, []
        if not items:
            return []
        out = []
        for title, body in batch(items):
            if self.demo:
                title = DEMO_PREFIX + title
            try:
                self._deliver(title, body)
            except Exception:
                log.exception("notification delivery failed")
            out.append((title, body))
        if len(items) > len(out):
            log.info("%d notifications merged into one", len(items) - len(out) + 1)
        return out

    def _loop(self):
        while not self._closed.wait(self.interval):
            self.flush()

    def close(self):
        """Stop the delivery thread. Anything still queued is dropped: the shell is exiting."""
        self._closed.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        with self._lock:
            dropped, self._pending = len(self._pending), []
        if dropped:
            log.info("%d queued notifications dropped at exit", dropped)
