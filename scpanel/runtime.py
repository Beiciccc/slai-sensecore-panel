"""Wiring shared by the command line and the desktop app: logging and the backend objects."""

import logging
import logging.handlers
import os
import sys
import time

from . import config as config_mod
from . import paths
from .collector import Collector
from .notify import Notifier
from .sco import Sco
from .store import Store

# Without O_BINARY, a descriptor from os.open is in text mode on Windows and the C runtime
# turns every "\n" into "\r\n" a second time, after the text layer already did.
O_BINARY = getattr(os, "O_BINARY", 0)


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Rotating log whose files (including each new one after a rollover) are mode 0600."""

    def _open(self):
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_APPEND | os.O_CREAT | O_BINARY, 0o600)
        try:
            os.chmod(self.baseFilename, 0o600)  # files left by older versions
        except OSError:
            pass
        return os.fdopen(fd, self.mode, encoding=self.encoding, errors=getattr(self, "errors", None))


def setup_logging(log_file, to_stderr=False):
    logger = logging.getLogger("scpanel")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = PrivateRotatingFileHandler(log_file, maxBytes=1000000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    # A Windows program built without a console has no stderr at all.
    if to_stderr and sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setLevel(logging.WARNING)
        sh.setFormatter(fmt)
        logger.addHandler(sh)


def build(args, log_to_stderr=False, notifier=None):
    """Create the backend objects for ``args`` (``data_dir``, ``demo``).

    ``notifier`` is what the collector sends notifications through; the desktop app passes
    its own, everything else gets the platform's default :class:`Notifier`.
    """
    base = paths.ensure_dir(paths.data_dir(args.data_dir))
    if args.demo:
        base = paths.ensure_dir(paths.demo_dir(base))
    setup_logging(paths.log_path(base), log_to_stderr)
    cfg_store = config_mod.ConfigStore(paths.config_path(base), demo=args.demo)
    store = Store(paths.db_path(base))
    aoss_opener = None
    if args.demo:
        from .demo import FakeAossOpener, FakeSco, seed_aoss_history, seed_history
        sco = FakeSco(latency=0.2, exec_latency=0.3)
        cfg = cfg_store.get()
        seed_history(store, sco.world, cfg["user_name"], time.time())
        seed_aoss_history(store, time.time(), cfg["aoss"]["max_pages"])
        aoss_opener = FakeAossOpener(latency=0.05)
    else:
        cfg = cfg_store.get()
        sco = Sco(cfg["sco_path"], cfg["profile"])
    if notifier is None:
        notifier = Notifier()
    collector = Collector(cfg_store, store, sco, notifier, demo=args.demo, data_dir=base, aoss_opener=aoss_opener)
    return base, cfg_store, store, sco, notifier, collector
