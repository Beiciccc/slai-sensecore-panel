"""Desktop notifications (macOS osascript, Linux notify-send)."""

import logging
import os
import shutil
import subprocess
import sys
import threading

log = logging.getLogger("scpanel.notify")

SUBTITLE = "SLAI 算力面板"


def _clean(text, limit=240):
    text = "".join(ch if ch >= " " else " " for ch in str(text or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def applescript_string(text):
    """Quote ``text`` as an AppleScript string literal."""
    return '"' + _clean(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def osascript_command(title, body, subtitle=SUBTITLE):
    script = "display notification %s with title %s subtitle %s" % (
        applescript_string(body), applescript_string(title), applescript_string(subtitle))
    return ["osascript", "-e", script]


def native_shell_handles_notifications():
    return os.environ.get("SCPANEL_NATIVE_NOTIFY") == "1"


class Notifier:
    def __init__(self, platform=None):
        self.platform = platform or sys.platform

    def method(self):
        if native_shell_handles_notifications():
            return "native-shell"
        if self.platform == "darwin":
            return "osascript"
        if self.platform.startswith("linux") and shutil.which("notify-send"):
            return "notify-send"
        return "none"

    def command(self, title, body):
        m = self.method()
        if m == "osascript":
            return osascript_command(title, body)
        if m == "notify-send":
            return ["notify-send", "-a", SUBTITLE, _clean(title, 120), _clean(body)]
        return None

    def send(self, title, body):
        """Fire-and-forget notification; returns True if a command was started."""
        cmd = self.command(title, body)
        if cmd is None:
            log.info("notification (not shown, method=%s): %s", self.method(), _clean(title, 80))
            return False

        def run():
            try:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=False)
            except (OSError, subprocess.SubprocessError) as e:
                log.warning("notification failed: %s", e)

        threading.Thread(target=run, name="notify", daemon=True).start()
        return True
