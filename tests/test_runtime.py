import logging
import os
import sys
import tempfile
import unittest
from unittest import mock

import _util  # noqa: F401

from scpanel import __main__ as cli
from scpanel import paths, runtime
from scpanel.notify import Notifier


def _reset_logging():
    logger = logging.getLogger("scpanel")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    logger.addHandler(logging.NullHandler())


class Args:
    def __init__(self, data_dir, demo=True):
        self.data_dir = data_dir
        self.demo = demo


class BuildTests(unittest.TestCase):
    def setUp(self):
        # Cleanups run last-in first-out: the files are closed before the folder goes.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(_reset_logging)

    def build(self, **kw):
        objs = runtime.build(Args(self.tmp.name), **kw)
        base, cfg_store, store, sco, notifier, collector = objs
        self.addCleanup(store.close)
        self.addCleanup(collector.stop)
        return objs

    def test_command_line_still_exports_the_helpers(self):
        self.assertIs(cli.build, runtime.build)
        self.assertIs(cli.setup_logging, runtime.setup_logging)
        self.assertIs(cli.PrivateRotatingFileHandler, runtime.PrivateRotatingFileHandler)

    def test_default_notifier(self):
        base, cfg_store, store, sco, notifier, collector = self.build()
        self.assertIsInstance(notifier, Notifier)
        self.assertIs(collector.notifier, notifier)
        self.assertEqual(base, os.path.join(self.tmp.name, "demo"))
        self.assertTrue(cfg_store.get()["workspace"])

    def test_given_notifier_reaches_the_collector(self):
        class Shell:
            def __init__(self):
                self.sent = []

            def send(self, title, body):
                self.sent.append((title, body))
                return True

            def method(self):
                return "desktop-shell"

        mine = Shell()
        _, _, _, _, notifier, collector = self.build(notifier=mine)
        self.assertIs(notifier, mine)
        self.assertIs(collector.notifier, mine)
        # This is the demo: nothing that happens there is shown by anybody.
        self.assertFalse(collector.tell("任务跑完", "eval-1 跑了 2 小时"))
        self.assertEqual((mine.sent, len(collector.messages()["messages"])), ([], 1))


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "panel.log")

    def tearDown(self):
        _reset_logging()
        self.tmp.cleanup()

    def handler_types(self):
        return sorted(type(h).__name__ for h in logging.getLogger("scpanel").handlers)

    def test_stderr_handler(self):
        runtime.setup_logging(self.path, to_stderr=True)
        self.assertEqual(self.handler_types(), ["PrivateRotatingFileHandler", "StreamHandler"])
        runtime.setup_logging(self.path)
        self.assertEqual(self.handler_types(), ["PrivateRotatingFileHandler"])

    def test_no_stderr_handler_without_a_console(self):
        with mock.patch.object(sys, "stderr", None):
            runtime.setup_logging(self.path, to_stderr=True)
            logging.getLogger("scpanel").warning("still logged to the file")
        self.assertEqual(self.handler_types(), ["PrivateRotatingFileHandler"])
        with open(self.path, encoding="utf-8") as f:
            self.assertIn("still logged to the file", f.read())

    def test_log_file_is_utf8_with_single_line_endings(self):
        runtime.setup_logging(self.path)
        log = logging.getLogger("scpanel")
        log.info("第一行 ✓")
        log.info("second")
        for h in log.handlers:
            h.flush()
        with open(self.path, "rb") as f:
            raw = f.read()
        self.assertNotIn(b"\r\r", raw)
        self.assertEqual(raw.count(b"\n"), 2)
        self.assertIn("第一行 ✓".encode("utf-8"), raw)


class DataDirTests(unittest.TestCase):
    def test_windows_uses_local_app_data(self):
        local = os.path.join("C:", "Users", "u", "AppData", "Local")
        env = {"LOCALAPPDATA": local, "APPDATA": os.path.join("C:", "Users", "u", "AppData", "Roaming")}
        self.assertEqual(paths.data_dir(platform="win32", environ=env), os.path.join(local, "SCPanel"))

    def test_windows_without_local_app_data(self):
        home = os.path.expanduser("~")
        self.assertEqual(paths.data_dir(platform="win32", environ={}),
                         os.path.join(home, "AppData", "Local", "SCPanel"))

    def test_other_systems_unchanged(self):
        home = os.path.expanduser("~")
        self.assertEqual(paths.data_dir(platform="darwin", environ={"LOCALAPPDATA": "x"}),
                         os.path.join(home, "Library", "Application Support", "SCPanel"))
        self.assertEqual(paths.data_dir(platform="linux", environ={}),
                         os.path.join(home, ".local", "share", "scpanel"))
        xdg = os.path.join(home, "xdg")
        self.assertEqual(paths.data_dir(platform="linux", environ={"XDG_DATA_HOME": xdg}),
                         os.path.join(xdg, "scpanel"))

    def test_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            for platform in ("win32", "darwin", "linux"):
                self.assertEqual(paths.data_dir(platform=platform, environ={"SCPANEL_HOME": d}), d)
                self.assertEqual(paths.data_dir(d, platform=platform, environ={"SCPANEL_HOME": "x"}), d)
            with mock.patch.dict(os.environ, {"SCPANEL_HOME": d}):
                self.assertEqual(paths.data_dir(), d)

    def test_current_system_default(self):
        with mock.patch.dict(os.environ, {"SCPANEL_HOME": ""}):
            got = paths.data_dir()
        if sys.platform == "win32":
            self.assertEqual(os.path.basename(got), "SCPanel")
            self.assertEqual(os.path.basename(os.path.dirname(got)).lower(), "local")
        elif sys.platform == "darwin":
            self.assertTrue(got.endswith(os.path.join("Application Support", "SCPanel")), got)
        else:
            self.assertEqual(os.path.basename(got), "scpanel")

    def test_desktop_files(self):
        base = os.path.join("data", "SCPanel")
        self.assertEqual(paths.desktop_lock_path(base), os.path.join(base, "desktop.lock"))
        self.assertEqual(paths.desktop_state_path(base), os.path.join(base, "desktop.json"))
        self.assertEqual(paths.webview_dir(base), os.path.join(base, "webview"))


if __name__ == "__main__":
    unittest.main()
