"""Desktop notifications (macOS osascript, Linux notify-send, Windows toasts via PowerShell)."""

import base64
import logging
import ntpath
import os
import re
import shutil
import subprocess
import sys
import threading
from xml.sax.saxutils import escape as _xml_escape

log = logging.getLogger("scpanel.notify")

SUBTITLE = "SLAI 算力面板"

# A toast needs a registered application id. Windows PowerShell ships with one, so the
# browser-mode panel can show toasts without installing anything.
POWERSHELL_APP_ID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
# Defined by the subprocess module only on Windows.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

_NOT_XML_CHARS = re.compile("[\ud800-\udfff￾￿]")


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


def xml_text(text):
    """Escape ``text`` for an XML text node or attribute; drops characters XML cannot hold."""
    text = _NOT_XML_CHARS.sub("�", text)
    return _xml_escape(text, {'"': "&quot;", "'": "&apos;"})


def toast_xml(title, body, attribution=SUBTITLE):
    return ('<toast><visual><binding template="ToastGeneric">'
            '<text>%s</text><text>%s</text><text placement="attribution">%s</text>'
            '</binding></visual></toast>') % (
        xml_text(_clean(title, 120)), xml_text(_clean(body)), xml_text(attribution))


def toast_script(title, body):
    """PowerShell that shows a toast. Title and body travel base64-encoded, so no text of
    theirs ever becomes part of a PowerShell string literal."""
    payload = base64.b64encode(toast_xml(title, body).encode("utf-8")).decode("ascii")
    return "; ".join([
        "$ErrorActionPreference = 'Stop'",
        "$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
        "ContentType = WindowsRuntime]",
        "$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
        "ContentType = WindowsRuntime]",
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument",
        "$xml.LoadXml([System.Text.Encoding]::UTF8.GetString("
        "[System.Convert]::FromBase64String('%s')))" % payload,
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml",
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'%s').Show($toast)" % POWERSHELL_APP_ID,
    ])


def powershell_path(environ=None):
    """Windows PowerShell from the system folder (not whatever comes first on PATH); None
    when it is not installed."""
    env = os.environ if environ is None else environ
    root = env.get("SystemRoot") or env.get("SYSTEMROOT") or env.get("windir")
    if root:
        path = ntpath.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        if os.path.isfile(path):
            return path
    return shutil.which("powershell.exe")


def powershell_toast_command(exe, title, body):
    return [exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-Command", toast_script(title, body)]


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
        if self.platform == "win32" and powershell_path():
            return "powershell-toast"
        return "none"

    def command(self, title, body):
        m = self.method()
        if m == "osascript":
            return osascript_command(title, body)
        if m == "notify-send":
            return ["notify-send", "-a", SUBTITLE, _clean(title, 120), _clean(body)]
        if m == "powershell-toast":
            return powershell_toast_command(powershell_path(), title, body)
        return None

    def send(self, title, body):
        """Fire-and-forget notification; returns True if a command was started."""
        cmd = self.command(title, body)
        if cmd is None:
            log.info("notification (not shown, method=%s): %s", self.method(), _clean(title, 80))
            return False
        kwargs = {}
        if self.platform == "win32":
            kwargs["creationflags"] = CREATE_NO_WINDOW  # no console window flashing up

        def run():
            try:
                subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=False, **kwargs)
            except (OSError, subprocess.SubprocessError, ValueError) as e:
                log.warning("notification failed: %s", e)

        threading.Thread(target=run, name="notify", daemon=True).start()
        return True
