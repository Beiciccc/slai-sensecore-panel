"""Locations of the data directory, configuration, database and log files."""

import os
import sys

APP_DIR_NAME = "SCPanel"


def data_dir(override=None):
    """Return the data directory (not created)."""
    if override:
        return os.path.abspath(os.path.expanduser(override))
    env = os.environ.get("SCPANEL_HOME")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", APP_DIR_NAME)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        return os.path.join(base, APP_DIR_NAME)
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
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


def web_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
