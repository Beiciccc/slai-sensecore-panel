"""Panel window: a Chromium-family browser in app mode (no tabs or address bar), else the
default browser.

Windows always has Edge, and most Linux desktops have Chrome or Chromium, so this gives a
window of its own without bundling a web engine."""

import collections
import logging
import ntpath
import os
import posixpath
import shutil
import subprocess
import sys
import threading
import time
import webbrowser

log = logging.getLogger("scpanel.desktop")

Browser = collections.namedtuple("Browser", "name exe confined")

# (name, path below %ProgramFiles(x86)%, %ProgramFiles% or %LOCALAPPDATA%, App Paths key)
WINDOWS_BROWSERS = (
    ("edge", r"Microsoft\Edge\Application\msedge.exe", "msedge.exe"),
    ("chrome", r"Google\Chrome\Application\chrome.exe", "chrome.exe"),
    ("brave", r"BraveSoftware\Brave-Browser\Application\brave.exe", "brave.exe"),
)
WINDOWS_ROOTS = ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")

# Commands looked up on PATH, in order. The last ones are the launchers Flatpak exports
# (only on PATH when the exports directory is).
LINUX_BROWSERS = (
    ("chrome", "google-chrome"),
    ("chrome", "google-chrome-stable"),
    ("chromium", "chromium"),
    ("chromium", "chromium-browser"),
    ("edge", "microsoft-edge"),
    ("edge", "microsoft-edge-stable"),
    ("brave", "brave-browser"),
    ("chrome", "com.google.Chrome"),
    ("chromium", "org.chromium.Chromium"),
    ("edge", "com.microsoft.Edge"),
    ("brave", "com.brave.Browser"),
)

# macOS is only a development target for the desktop shell (the real macOS app has its own window).
MAC_BROWSERS = (
    ("chrome", "Google Chrome.app/Contents/MacOS/Google Chrome"),
    ("edge", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ("chromium", "Chromium.app/Contents/MacOS/Chromium"),
    ("brave", "Brave Browser.app/Contents/MacOS/Brave Browser"),
)

WINDOW_SIZE = "1280,860"
# Windows process creation flags (the constants only exist in the Windows build of subprocess).
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def _registry_app_path(exe_name):
    """The App Paths registration of ``exe_name`` (HKLM first, then HKCU), or None."""
    try:
        import winreg
    except ImportError:
        return None
    sub = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe_name
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, sub) as key:
                value = winreg.QueryValueEx(key, None)[0]
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            return value.strip().strip('"')
    return None


def _file_head(path, size=4096):
    try:
        with open(path, "rb") as f:
            return f.read(size)
    except OSError:
        return b""


def _confined(path, realpath=os.path.realpath, head=None):
    """True for Snap and Flatpak browsers.

    Their sandbox cannot write to hidden directories in the home folder, so they must not
    get a ``--user-data-dir`` there. Ubuntu's ``chromium-browser`` is a small script that
    starts the Snap, so scripts mentioning /snap/ count as well."""
    head = _file_head if head is None else head
    if path.startswith("/snap/") or "/flatpak/exports/bin/" in path:
        return True
    real = realpath(path)
    if real.startswith("/snap/") or "/flatpak/exports/bin/" in real or real.endswith("/usr/bin/snap"):
        return True
    data = head(real)
    return data[:2] == b"#!" and b"/snap/" in data


def find_browser(platform=None, env=None, which=shutil.which, isfile=os.path.isfile, registry=None,
                 realpath=os.path.realpath, head=None):
    """The first Chromium-family browser found, as a ``Browser``, or None."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform == "win32":
        registry = _registry_app_path if registry is None else registry
        for name, rel, exe_name in WINDOWS_BROWSERS:
            for root in WINDOWS_ROOTS:
                base = env.get(root)
                if base:
                    exe = ntpath.join(base, rel)
                    if isfile(exe):
                        return Browser(name, exe, False)
            exe = registry(exe_name)
            if exe and isfile(exe):
                return Browser(name, exe, False)
        return None
    if platform == "darwin":
        roots = ["/Applications"]
        home = env.get("HOME")
        if home:
            roots.append(posixpath.join(home, "Applications"))
        for name, rel in MAC_BROWSERS:
            for root in roots:
                exe = posixpath.join(root, rel)
                if isfile(exe):
                    return Browser(name, exe, False)
        return None
    for name, cmd in LINUX_BROWSERS:
        exe = which(cmd, path=env.get("PATH"))
        if exe:
            return Browser(name, exe, _confined(exe, realpath, head))
    return None


def app_command(browser, url, profile_dir):
    """Command line that opens ``url`` as an app window with its own browser profile."""
    cmd = [browser.exe, "--app=" + url]
    if profile_dir and not browser.confined:
        cmd.append("--user-data-dir=" + profile_dir)
    cmd += ["--no-first-run", "--no-default-browser-check", "--window-size=" + WINDOW_SIZE]
    return cmd


def _popen_options():
    opts = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
            "close_fds": True}
    if os.name == "nt":
        # Detached: the browser must not share (or keep open) a console of ours, and must
        # outlive the shell.
        opts["creationflags"] = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        opts["start_new_session"] = True
    return opts


class BrowserProcesses:
    """Browser processes this copy started for its own window profile, while they run.

    Chromium's top-level windows belong to the browser's main process. Started with a
    profile of its own, the process Popen returns is that main process; a later start with
    the same profile hands its URL over to it and exits. So a window owned by one of these
    PIDs is one of this copy's panel windows, and no other window (an ordinary browser
    window, or another copy's panel such as a demo copy) is ever raised in its place."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pids = set()
        self._windows = set()

    def add(self, pid):
        with self._lock:
            self._pids.add(pid)

    def discard(self, pid):
        with self._lock:
            self._pids.discard(pid)

    def pids(self):
        with self._lock:
            return frozenset(self._pids)

    # A browser that was already running with this profile (for example one left open when
    # the app was quit and started again) takes over the window, and the process started here
    # exits at once. Its PID then says nothing, so the windows themselves are remembered too.
    def add_windows(self, hwnds):
        with self._lock:
            self._windows.update(hwnds)

    def windows(self):
        with self._lock:
            return frozenset(self._windows)

    def clear(self):
        """Forget everything: the open windows point at a server that is gone."""
        with self._lock:
            self._pids.clear()
            self._windows.clear()


def _reap(proc, name, owned=None):
    # Wait in the background so the child does not linger as a zombie; an early error
    # exit usually means the browser refused the profile directory.
    try:
        code = proc.wait()
    finally:
        if owned is not None:
            owned.discard(proc.pid)
    if code:
        log.warning("%s exited with status %s", name, code)


def _focus_window(title, pids, hwnds=frozenset()):
    """Bring an open panel window to the front (Windows only; elsewhere nothing is found)."""
    if os.name != "nt":
        return False
    from . import win32
    return win32.focus_window(title, pids, hwnds=hwnds)


def _panel_windows(title):
    """The panel windows open now (Windows only; elsewhere none can be told apart)."""
    if os.name != "nt":
        return frozenset()
    from . import win32
    return win32.panel_windows(title)


LEARN_SECONDS = 30
LEARN_INTERVAL = 0.5


def _learn_windows(owned, title, before, list_windows, seconds=LEARN_SECONDS,
                   interval=LEARN_INTERVAL, sleep=time.sleep):
    # The page sets its title once it has loaded, so the new window shows up a little after
    # the browser starts. Anything titled like a panel that was not there before is ours.
    for _ in range(max(1, int(seconds / interval))):
        sleep(interval)
        try:
            new = list_windows(title) - before
        except Exception:
            log.debug("could not list the panel windows", exc_info=True)
            return
        if new:
            owned.add_windows(new)
            return


def _allow_foreground():
    # On Windows a new process may only take the foreground if the one starting it may;
    # without this the window can open behind others with just a flashing taskbar button.
    if os.name != "nt":
        return
    try:
        from . import win32
        win32.allow_set_foreground()
    except Exception:
        log.debug("could not pass on the foreground right", exc_info=True)


def open_app_window(url, profile_dir, focus_existing=True, find=None, popen=subprocess.Popen,
                    fallback=webbrowser.open, focus=_focus_window, title=None, owned=None,
                    list_windows=_panel_windows, learn=True):
    """Show the panel. Returns how: "focused", the browser name, or "default-browser".

    ``focus_existing`` is false when an open window would be stale (the backend moved to
    another port), so a new window is opened instead of raising the old one, and ``owned``
    forgets the old windows. Only windows this copy opened (recorded in ``owned``, a
    BrowserProcesses) whose title is exactly ``title`` are raised; without any, a new window
    is opened."""
    if title is None:
        from .core import APP_NAME
        title = APP_NAME
    if owned is not None and not focus_existing:
        owned.clear()
    pids = owned.pids() if owned is not None else frozenset()
    hwnds = owned.windows() if owned is not None else frozenset()
    if focus_existing and (pids or hwnds):
        try:
            if focus(title, pids, hwnds):
                return "focused"
        except Exception:
            log.exception("could not look for an open panel window")
    before = frozenset()
    if owned is not None and learn:
        try:
            before = list_windows(title)
        except Exception:
            log.debug("could not list the panel windows", exc_info=True)
    browser = (find or find_browser)()
    if browser is not None:
        if profile_dir and not browser.confined:
            try:
                os.makedirs(profile_dir, mode=0o700, exist_ok=True)
            except OSError as e:
                log.warning("cannot create the window profile directory: %s", e)
        _allow_foreground()
        try:
            proc = popen(app_command(browser, url, profile_dir), **_popen_options())
        except (OSError, ValueError) as e:
            log.warning("could not start %s (%s); using the default browser", browser.name, e)
        else:
            if owned is not None:
                owned.add(proc.pid)
                if learn and os.name == "nt":
                    threading.Thread(target=_learn_windows,
                                     args=(owned, title, before, list_windows),
                                     name="window-learn", daemon=True).start()
            threading.Thread(target=_reap, args=(proc, browser.name, owned), name="browser-wait",
                             daemon=True).start()
            log.info("panel window opened with %s", browser.name)
            return browser.name
    else:
        log.info("no Chromium-family browser found; using the default browser")
    fallback(url)
    return "default-browser"


def open_in_browser(url):
    return webbrowser.open(url)
