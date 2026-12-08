"""PyInstaller entry point of the desktop app ("SLAI Panel.exe", "slai-panel").

Runs ``scpanel app`` unless the arguments name another command, so the same binary also
answers ``version``, ``doctor`` and the rest."""

import os
import sys


def _restore_library_path(environ=None, frozen=None, platform=None):
    """Give programs started from a frozen Linux build the user's own LD_LIBRARY_PATH.

    The PyInstaller bootloader points LD_LIBRARY_PATH at the bundled libraries; a browser,
    notify-send or sco started with that setting could load them instead of their own. This
    process is not affected: the dynamic loader read the variable when the process started."""
    env = os.environ if environ is None else environ
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    platform = platform or sys.platform
    if not frozen or not platform.startswith("linux"):
        return
    orig = env.get("LD_LIBRARY_PATH_ORIG")
    if orig:
        env["LD_LIBRARY_PATH"] = orig
    else:
        env.pop("LD_LIBRARY_PATH", None)


def _prepare():
    _restore_library_path()
    if not getattr(sys, "frozen", False):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)
    # A Windows program built without a console starts with no stdout/stderr.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def app_argv(argv, commands):
    """``argv`` with "app" in front unless it already names a command."""
    argv = list(argv)
    if any(a in commands for a in argv):
        return argv
    return ["app"] + argv


def main():
    _prepare()
    from scpanel.__main__ import COMMANDS, main as cli_main
    return cli_main(app_argv(sys.argv[1:], COMMANDS))


if __name__ == "__main__":
    sys.exit(main())
