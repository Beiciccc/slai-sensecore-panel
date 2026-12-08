"""Desktop app for Windows and Linux: tray icon, notifications and a panel window.

The platform modules (win32, linux) are imported only where they apply, so this package
imports cleanly everywhere."""


def main(args):
    """Entry point of ``python -m scpanel app``; returns the exit status."""
    from .core import main as run
    return run(args)
