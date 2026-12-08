"""Start the desktop app at login: the HKCU Run key on Windows, XDG autostart on Linux."""

import ast
import logging
import ntpath
import os
import re
import shutil
import subprocess
import sys

log = logging.getLogger("scpanel.desktop")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# The Windows installer writes and removes the same value, so both stay in step.
RUN_VALUE = "SLAI Panel"
# Task Manager and Settings > Apps > Startup switch a Run entry off here, under the same value
# name, without touching the Run value itself.
STARTUP_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
# The windowed program of the Windows bundle (packaging/windows/slai-panel.spec). The bundle also
# has the console program scpanel.exe, which must never be what Windows starts at sign-in.
APP_EXE = "SLAI Panel.exe"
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
        if p == "win32":
            return _frozen_windows_command(executable, isfile) + extra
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


def _frozen_windows_command(executable, isfile):
    """The login command of the Windows bundle, whichever of its two programs is running.

    It names the windowed program in the form the installer writes (slai-panel.iss), so the
    app and the installer produce the same Run value. That program adds "app" by itself
    (packaging/entry_app.py); the console program scpanel.exe does not, so pointing the entry
    at it would end in an argument error, and its console window would stay open all session."""
    if ntpath.normcase(ntpath.basename(executable)) == ntpath.normcase(APP_EXE):
        return [executable, "--background"]
    app_exe = ntpath.join(ntpath.dirname(executable), APP_EXE)
    if isfile(app_exe):
        return [app_exe, "--background"]
    # A console program without the windowed one beside it: name the command explicitly.
    return [executable, "app", "--background"]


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


def _win_disabled(reg=None):
    """True when the Run entry was switched off in Task Manager or the Startup settings.

    Windows stores 02 00 00 00 ... for on and 03 00 00 00 plus a time stamp for off; the
    lowest bit of the first byte is what differs."""
    reg = reg or _winreg()
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, STARTUP_APPROVED_KEY, 0, reg.KEY_READ)
    except OSError:
        return False
    try:
        data = reg.QueryValueEx(key, RUN_VALUE)[0]
    except OSError:
        return False
    finally:
        reg.CloseKey(key)
    return isinstance(data, (bytes, bytearray)) and len(data) > 0 and bool(data[0] & 1)


def split_windows_command(text):
    """Split a Run-key command line as Windows does (CommandLineToArgvW).

    The program name ends at the closing quote or the first blank and has no escapes; the
    arguments follow the C runtime rules that subprocess.list2cmdline writes for."""
    s = text.lstrip(" \t")
    n = len(s)
    if s.startswith('"'):
        end = s.find('"', 1)
        prog, i = (s[1:], n) if end < 0 else (s[1:end], end + 1)
    else:
        i = 0
        while i < n and s[i] not in " \t":
            i += 1
        prog = s[:i]
    args = [prog]
    while True:
        while i < n and s[i] in " \t":
            i += 1
        if i >= n:
            return args
        cur, quoted = [], False
        while i < n:
            ch = s[i]
            if ch == "\\":
                j = i
                while j < n and s[j] == "\\":
                    j += 1
                count = j - i
                if j < n and s[j] == '"':
                    # 2n backslashes and a quote: n backslashes, the quote delimits;
                    # 2n+1 backslashes and a quote: n backslashes and a literal quote.
                    cur.append("\\" * (count // 2))
                    if count % 2:
                        cur.append('"')
                        j += 1
                else:
                    cur.append("\\" * count)
                i = j
                continue
            if ch == '"':
                if quoted and i + 1 < n and s[i + 1] == '"':
                    cur.append('"')  # "" inside quotes is a literal quote
                    i += 2
                    continue
                quoted = not quoted
                i += 1
                continue
            if ch in " \t" and not quoted:
                break
            cur.append(ch)
            i += 1
        args.append("".join(cur))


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


def _entry_enabled(text):
    # Desktop environments switch an autostart entry off with Hidden=true (XDG, XFCE, KDE)
    # or X-GNOME-Autostart-enabled=false (gnome-session-properties).
    flat = text.replace(" ", "")
    return "Hidden=true" not in flat and "X-GNOME-Autostart-enabled=false" not in flat


def _linux_enabled(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    return _entry_enabled(text)


def _unescape_string(text):
    """Undo the string escaping of the Desktop Entry file format (the reverse of _string_value)."""
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append({"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}.get(nxt, "\\" + nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse_exec(value):
    """The argument list of an Exec value, as a desktop session would run it.

    Raises ValueError on an unterminated quote. Field codes such as %f are dropped and %%
    becomes %, so the result of exec_line(cmd) parses back to cmd."""
    text = _unescape_string(value)
    args, cur, in_arg, quoted, i = [], [], False, False, 0
    while i < len(text):
        ch = text[i]
        if quoted:
            if ch == "\\" and i + 1 < len(text) and text[i + 1] in '"`$\\':
                cur.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                quoted = False
            else:
                cur.append(ch)
            i += 1
            continue
        if ch == '"':
            quoted = in_arg = True
        elif ch in " \t\n":
            if in_arg:
                args.append("".join(cur))
                cur, in_arg = [], False
        else:
            cur.append(ch)
            in_arg = True
        i += 1
    if quoted:
        raise ValueError("unterminated quote in Exec")
    if in_arg:
        args.append("".join(cur))
    return [a.replace("%%", "%") for a in args if not re.fullmatch(r"%[a-zA-Z]", a)]


def _desktop_value(text, key):
    """Value of ``key`` in the [Desktop Entry] group, or None."""
    group = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1]
            continue
        if group != "Desktop Entry" or "=" not in line or line.startswith("#"):
            continue
        k, _, v = line.partition("=")
        if k.strip() == key:
            return v.strip()
    return None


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


# --------------------------------------------------------------------- refresh

def _program_exists(prog):
    if not prog:
        return False
    if os.path.isabs(prog) or ntpath.isabs(prog):
        return os.path.isfile(prog) and os.access(prog, os.X_OK)
    return shutil.which(prog) is not None


def _script_argv(script):
    """The argument list a Windows source-run entry passes to main() inside its -c script."""
    try:
        tree = ast.parse(script)
    except (SyntaxError, ValueError):
        return []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) != 1:
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name != "main":
            continue
        try:
            value = ast.literal_eval(node.args[0])
        except (ValueError, SyntaxError):
            continue
        if isinstance(value, (list, tuple)) and all(isinstance(a, str) for a in value):
            return list(value)
    return []


def data_dir_argument(argv):
    """The --data-dir value of an existing login command, or None."""
    for i, a in enumerate(argv):
        if a == "--data-dir" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--data-dir="):
            return a[len("--data-dir="):]
    if "-c" in argv[:-1]:
        inner = _script_argv(argv[argv.index("-c") + 1])
        if inner:
            return data_dir_argument(inner)
    return None


def _runs_from_source(argv, workdir):
    """Whether a login command starts the package from a source tree (a checkout).

    Such commands run the interpreter, which always exists, so the program check alone never
    finds them stale: "-m scpanel" with a Path= folder on Linux, or the -c form on Windows."""
    if workdir:
        return True
    if argv[1:3] == ["-m", "scpanel"]:
        return True
    return "-c" in argv[1:2] and len(argv) > 2 and "scpanel" in argv[2]


def _source_tree(argv, workdir):
    """The folder a source-tree login command imports the package from, if it can be told."""
    if workdir:
        return workdir
    if "-c" in argv[1:2] and len(argv) > 2:
        m = re.search(r"sys\.path\.insert\(0,\s*('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")\)", argv[2])
        if m:
            try:
                return ast.literal_eval(m.group(1))
            except (ValueError, SyntaxError):
                return None
    return None


def _stale_source_entry(argv, workdir, env, frozen):
    """A login command that starts a source tree is stale when this process is an installed
    copy (the install supersedes the checkout, which may be deleted next) or when the source
    tree it imports from is gone."""
    if not _runs_from_source(argv, workdir):
        return False
    frozen_now = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen_now or env.get(LAUNCHER_ENV):
        return True
    tree = _source_tree(argv, workdir)
    return bool(tree) and not os.path.isfile(os.path.join(tree, "scpanel", "__init__.py"))


def refresh(platform=None, env=None, reg=None, frozen=None):
    """Repair the login item after an install moved the program it starts.

    Returns "missing" (no login item), "disabled" (switched off by the user, left alone),
    "current" (it still starts this installation, left alone) or "updated" (rewritten for
    this installation, keeping its --data-dir). An item that starts the program from a source
    checkout counts as outdated once an installed copy runs this, or once the checkout is gone. Raises AutostartError when it cannot read or
    write the item."""
    p = _platform(platform)
    env = os.environ if env is None else env
    workdir = None
    try:
        if p == "win32":
            value = _win_get(reg)
            if value is None:
                return "missing"
            if _win_disabled(reg):
                return "disabled"
            argv = split_windows_command(value)
        elif p.startswith("linux"):
            try:
                # A hand-edited file need not be valid UTF-8; the keys read here are ASCII.
                with open(autostart_path(env), "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except FileNotFoundError:
                return "missing"
            if not _entry_enabled(text):
                return "disabled"
            try:
                argv = parse_exec(_desktop_value(text, "Exec") or "")
            except ValueError:
                argv = []  # an entry nobody can start; rewrite it
            workdir = _desktop_value(text, "Path")
            workdir = _unescape_string(workdir) if workdir else None
        else:
            raise AutostartError("这个系统上不支持开机自动启动")
    except OSError as e:
        raise AutostartError("无法读取开机自动启动项：%s" % (e.strerror or e))
    if argv and _program_exists(argv[0]) and not _stale_source_entry(argv, workdir, env, frozen):
        return "current"
    data_dir = data_dir_argument(argv)
    log.info("autostart entry no longer starts this installation (%r); rewriting it", argv[:1])
    set_enabled(True, p, env, reg=reg, data_dir=data_dir, frozen=frozen)
    return "updated"
