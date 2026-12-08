"""Locations of the data directory, configuration, database and log files."""

import os
import sys

APP_DIR_NAME = "SCPanel"


def data_dir(override=None, platform=None, environ=None):
    """Return the data directory (not created).

    ``platform`` and ``environ`` default to ``sys.platform`` and ``os.environ``; tests pass
    other values to check the rules of another system.
    """
    env = os.environ if environ is None else environ
    platform = platform or sys.platform
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if env.get("SCPANEL_HOME"):
        return os.path.abspath(os.path.expanduser(env["SCPANEL_HOME"]))
    home = os.path.expanduser("~")
    if platform == "darwin":
        return os.path.join(home, "Library", "Application Support", APP_DIR_NAME)
    if platform == "win32":
        # The database and logs belong to this computer: under the roaming profile they
        # would be copied around at every sign-in on a domain account.
        base = env.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return os.path.join(base, APP_DIR_NAME)
    base = env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, "scpanel")


def demo_dir(base):
    return os.path.join(base, "demo")


def ensure_dir(path):
    """Create ``path`` if needed and make it private (0700), also when it already existed."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass  # not our directory; leave it as it is
    return path


def config_path(base):
    return os.path.join(base, "config.json")


def db_path(base):
    return os.path.join(base, "panel.db")


def log_path(base):
    return os.path.join(base, "panel.log")


def desktop_lock_path(base):
    """Lock file held by the running desktop app (one app per data directory)."""
    return os.path.join(base, "desktop.lock")


def desktop_state_path(base):
    """Port and secret of the running desktop app's control channel."""
    return os.path.join(base, "desktop.json")


def webview_dir(base):
    """Browser profile of the app window, kept apart from the user's own browser profile."""
    return os.path.join(base, "webview")


def web_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
