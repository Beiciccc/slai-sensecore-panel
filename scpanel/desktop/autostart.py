"""Start the desktop app at login: the HKCU Run key on Windows, XDG autostart on Linux."""

import logging
import ntpath
import os
import subprocess
import sys

log = logging.getLogger("scpanel.desktop")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# The Windows installer writes and removes the same value, so both stay in step.
RUN_VALUE = "SLAI Panel"
DESKTOP_FILE = "slai-panel.desktop"
LAUNCHER_ENV = "SCPANEL_LAUNCHER"

# Characters that force an Exec argument into double quotes (Desktop Entry Specification).
_EXEC_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


class AutostartError(Exception):
    pass


def _platform(platform):
    return platform or sys.platform


def supported(demo=False, platform=None):
    """Windows and Linux only, and never for demo data (a demo copy should not start at login)."""
    p = _platform(platform)
    return not demo and (p == "win32" or p.startswith("linux"))


def package_parent():
    """Directory that contains the ``scpanel`` package (what must be on sys.path)."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(here))


def launch_command(platform=None, env=None, frozen=None, executable=None, isfile=os.path.isfile,
                   data_dir=None):
    """The command that starts the app in the background, as a list."""
    p = _platform(platform)
    env = os.environ if env is None else env
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    executable = executable or sys.executable
    extra = ["--data-dir", data_dir] if data_dir else []
    if frozen:
        return [executable, "--background"] + extra
    launcher = env.get(LAUNCHER_ENV)
    if launcher:
        return [launcher, "app", "--background"] + extra
    argv = ["app", "--background"] + extra
    if p == "win32":
        # pythonw.exe has no console window; the -c form works without the package being
        # installed and without depending on the working directory.
        exe_dir = ntpath.dirname(executable)
        pythonw = ntpath.join(exe_dir, "pythonw.exe") if exe_dir else "pythonw.exe"
        exe = pythonw if isfile(pythonw) else executable
        script = ("import sys;sys.path.insert(0,%r);from scpanel.__main__ import main;"
                  "sys.exit(main(%r))" % (package_parent(), argv))
        return [exe, "-c", script]
    return [executable, "-m", "scpanel"] + argv


# --------------------------------------------------------------------- Windows

def _winreg():
    import winreg
    return winreg


def _win_get(reg=None):
    reg = reg or _winreg()
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_READ)
    except OSError:
        return None
    try:
        value = reg.QueryValueEx(key, RUN_VALUE)[0]
    except OSError:
        return None
    finally:
        reg.CloseKey(key)
    return value if isinstance(value, str) and value.strip() else None


def _win_set(enabled, cmd, reg=None):
    reg = reg or _winreg()
    key = reg.CreateKeyEx(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE)
    try:
        if enabled:
            reg.SetValueEx(key, RUN_VALUE, 0, reg.REG_SZ, subprocess.list2cmdline(cmd))
        else:
            try:
                reg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
    finally:
        reg.CloseKey(key)


# ----------------------------------------------------------------------- Linux

def autostart_path(env=None):
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "autostart", DESKTOP_FILE)


def _string_value(text):
    """Escape a Desktop Entry string value."""
    return (text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")
            .replace("\r", "\\r"))


def exec_argument(arg):
    """Quote one Exec argument as the Desktop Entry Specification asks."""
    arg = arg.replace("%", "%%")  # a lone % would start a field code
    if arg and not any(ch in _EXEC_RESERVED for ch in arg):
        return arg
    inner = "".join("\\" + ch if ch in '"`$\\' else ch for ch in arg)
    return '"' + inner + '"'


def exec_line(cmd):
    """The Exec value for ``cmd``. Quoting comes first; the string escaping of the file
    format is applied on top, which is why a literal backslash ends up as four."""
    return _string_value(" ".join(exec_argument(a) for a in cmd))


def desktop_entry(cmd, workdir=None, icon=None):
    from .core import APP_NAME
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=" + APP_NAME,
        "Name[en]=SLAI Panel",
        "Comment=" + "开机后在托盘里显示 SenseCore 算力状态",
        "Exec=" + exec_line(cmd),
        "Icon=" + _string_value(icon or "slai-panel"),
        "Terminal=false",
        "X-GNOME-Autostart-enabled=true",
    ]
    if workdir:
        lines.append("Path=" + _string_value(workdir))
    return "\n".join(lines) + "\n"


def _linux_icon(env):
    # An installed launcher has also installed the themed icon; a plain source checkout
    # points at the PNG inside the package.
    if env.get(LAUNCHER_ENV):
        return "slai-panel"
    png = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons", "app-256.png")
    return png if os.path.isfile(png) else "slai-panel"


def _linux_enabled(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    flat = text.replace(" ", "")
    return "Hidden=true" not in flat and "X-GNOME-Autostart-enabled=false" not in flat


def _linux_set(enabled, cmd, path, workdir, icon):
    if not enabled:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(desktop_entry(cmd, workdir, icon))
    os.replace(tmp, path)


# ---------------------------------------------------------------------- public

def is_enabled(platform=None, env=None, reg=None):
    p = _platform(platform)
    try:
        if p == "win32":
            return _win_get(reg) is not None
        if p.startswith("linux"):
            return _linux_enabled(autostart_path(env))
    except Exception:
        log.exception("cannot read the autostart setting")
    return False


def set_enabled(enabled, platform=None, env=None, reg=None, data_dir=None, frozen=None):
    """Turn starting at login on or off. Raises AutostartError with a readable message."""
    p = _platform(platform)
    env = os.environ if env is None else env
    cmd = launch_command(p, env, frozen=frozen, data_dir=data_dir)
    try:
        if p == "win32":
            _win_set(enabled, cmd, reg)
        elif p.startswith("linux"):
            frozen_now = getattr(sys, "frozen", False) if frozen is None else frozen
            workdir = None if frozen_now or env.get(LAUNCHER_ENV) else package_parent()
            _linux_set(enabled, cmd, autostart_path(env), workdir, _linux_icon(env))
        else:
            raise AutostartError("这个系统上不支持开机自动启动")
    except OSError as e:
        raise AutostartError("无法%s开机自动启动：%s" % ("开启" if enabled else "关闭", e.strerror or e))
    log.info("autostart %s", "enabled" if enabled else "disabled")
