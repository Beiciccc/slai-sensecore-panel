import errno
import io
import json
import logging
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from _util import NOW, ROOT

from scpanel import __main__ as cli
from scpanel import __version__, paths
from scpanel import sco as sco_mod
from scpanel.collector import Collector
from scpanel.config import ConfigStore
from scpanel.demo import FakeSco
from scpanel.store import Store


class ArgTests(unittest.TestCase):
    def test_default_is_serve(self):
        a = cli.parse_args([])
        self.assertEqual(a.cmd, "serve")
        a = cli.parse_args(["--demo", "--port", "0", "--no-browser", "--announce"])
        self.assertEqual((a.cmd, a.demo, a.port, a.no_browser, a.announce), ("serve", True, 0, True, True))

    def test_subcommands(self):
        self.assertTrue(cli.parse_args(["snapshot", "--json"]).json)
        a = cli.parse_args(["--demo", "snapshot"])
        self.assertEqual((a.cmd, a.demo), ("snapshot", True))
        self.assertEqual(cli.parse_args(["top", "--demo"]).cmd, "top")
        self.assertEqual(cli.parse_args(["doctor", "--data-dir", "/tmp/x"]).data_dir, "/tmp/x")

    def test_version(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["version"]), 0)
        self.assertEqual(buf.getvalue().strip(), "scpanel %s" % __version__)
        self.assertEqual(__version__, "0.3.0")

    def test_app_command(self):
        a = cli.parse_args(["app"])
        self.assertEqual((a.cmd, a.demo, a.background, a.quit, a.autostart, a.self_test, a.data_dir),
                         ("app", False, False, False, None, None, None))
        a = cli.parse_args(["--demo", "app", "--background", "--data-dir", "d"])
        self.assertEqual((a.cmd, a.demo, a.background, a.data_dir), ("app", True, True, "d"))
        self.assertTrue(cli.parse_args(["app", "--quit"]).quit)
        self.assertEqual(cli.parse_args(["app", "--autostart", "on"]).autostart, "on")
        self.assertEqual(cli.parse_args(["app", "--autostart", "off"]).autostart, "off")
        self.assertEqual(cli.parse_args(["app", "--autostart", "refresh"]).autostart, "refresh")
        self.assertEqual(cli.parse_args(["app", "--demo", "--self-test", "st.json"]).self_test, "st.json")
        self.assertIn("app", cli.COMMANDS)
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.parse_args(["app", "--autostart", "maybe"])
            with self.assertRaises(SystemExit):
                cli.parse_args(["serve", "--background"])

    def test_app_is_handed_to_the_desktop_package(self):
        seen = []
        fake = types.ModuleType("scpanel.desktop")
        fake.main = lambda args: seen.append(args) or 7
        with mock.patch.dict(sys.modules, {"scpanel.desktop": fake}):
            self.assertEqual(cli.main(["app", "--background", "--demo"]), 7)
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].cmd, seen[0].background, seen[0].demo), ("app", True, True))


class RenderTests(unittest.TestCase):
    @staticmethod
    def demo_snapshot():
        with tempfile.TemporaryDirectory() as d:
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
            store = Store(os.path.join(d, "panel.db"))
            col = Collector(cfg, store, FakeSco(clock=lambda: NOW), demo=True, clock=lambda: NOW)
            try:
                return col.run_cycle(backfill="sync")
            finally:
                col.stop()
                store.close()

    def test_render_text(self):
        text = cli.render_text(self.demo_snapshot(), 120, now=NOW)
        self.assertIn("全空间", text)
        self.assertIn("gpu-cluster-a", text)
        self.assertIn("演示数据", text)

    def test_node_and_gpu_lines(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sco_mod, "tty_supported", lambda: True):
            cfg = ConfigStore(os.path.join(d, "config.json"), demo=True)
            store = Store(os.path.join(d, "panel.db"))
            col = Collector(cfg, store, FakeSco(clock=lambda: NOW), demo=True, clock=lambda: NOW)
            col.gpu.supported = True
            try:
                col.run_cycle(backfill="sync")
                col.gpu.run_round()
                col.rebuild_snapshot()
                snap = col.snapshot()
            finally:
                col.stop()
                store.close()
        text = cli.render_text(snap, 140, now=NOW)
        node = next(line for line in text.splitlines() if line.startswith("节点"))
        self.assertIn("在跑 %d 个节点" % snap["node_mix"]["running"]["nodes"], node)
        self.assertRegex(node, r"\d卡×\d")
        gpu_line = next(line for line in text.splitlines() if line.startswith("显卡"))
        self.assertIn("平均利用率", gpu_line)
        snap["gpu"]["reason"] = "unsupported"
        self.assertIn("本平台暂不支持显卡采样", cli.render_text(snap, 140, now=NOW))
        snap["config"]["user_name"] = ""
        self.assertNotIn("节点    在跑", cli.render_text(snap, 140, now=NOW))

    def test_mig_jobs_and_cluster_job_counts(self):
        snap = self.demo_snapshot()
        base = snap["jobs"][0]
        snap["jobs"] = [
            dict(base, name="pt-mig00001", display_name="mig-run", mine=True, gpus=0, mig=2, quota="SPOT",
                 phase="queued", wait_s=600, run_s=None, cluster="debug-mig-cluster-a"),
            dict(base, name="pt-gpu00001", display_name="gpu-run", mine=True, gpus=4, mig=0, quota="RESERVED",
                 phase="running", wait_s=60, run_s=600, cluster="gpu-cluster-a"),
        ]
        text = cli.render_text(snap, 120, now=NOW)
        lines = text.splitlines()
        mig = next(line for line in lines if "pt-mig00001" in line)
        self.assertIn("MIG×2闲时", mig)
        self.assertNotIn("0卡", mig)
        self.assertIn("4卡标准", next(line for line in lines if "pt-gpu00001" in line))
        self.assertIn("排队卡/任务", text)
        for c in snap["clusters"]:
            row = next(line for line in lines if line.startswith(c["name"] + " "))
            self.assertIn("%d/%d" % (c["queued_gpus"], c["queued_jobs"]), row)
            self.assertIn("%d/%d" % (c["running_gpus"], c["running_jobs"]), row)


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@unittest.skipUnless(os.name == "posix", "POSIX file modes")
class FileModeTests(unittest.TestCase):
    def setUp(self):
        self.umask = os.umask(0o022)
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        os.umask(self.umask)
        logger = logging.getLogger("scpanel")
        for h in list(logger.handlers):
            logger.removeHandler(h)
            h.close()
        logger.addHandler(logging.NullHandler())
        self.tmp.cleanup()

    def test_ensure_dir_tightens_existing_directory(self):
        d = os.path.join(self.tmp.name, "data")
        os.mkdir(d, 0o755)
        self.assertEqual(paths.ensure_dir(d), d)
        self.assertEqual(_mode(d), 0o700)
        nested = os.path.join(self.tmp.name, "a", "b")
        paths.ensure_dir(nested)
        self.assertEqual(_mode(nested), 0o700)

    def test_demo_run_creates_private_base_directory(self):
        base = os.path.join(self.tmp.name, "SCPanel")
        args = cli.parse_args(["snapshot", "--demo", "--data-dir", base])
        _, _, store, _, _, collector = cli.build(args)
        collector.stop()
        store.close()
        self.assertEqual(_mode(base), 0o700)
        self.assertEqual(_mode(os.path.join(base, "demo")), 0o700)
        for name in ("config.json", "panel.db", "panel.log"):
            self.assertEqual(_mode(os.path.join(base, "demo", name)), 0o600, name)

    def test_log_files_stay_private_after_rotation(self):
        path = os.path.join(self.tmp.name, "panel.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("old\n")
        os.chmod(path, 0o644)
        cli.setup_logging(path)
        self.assertEqual(_mode(path), 0o600)
        log = logging.getLogger("scpanel")
        for _ in range(1300):
            log.info("x" * 1000)
        self.assertTrue(os.path.exists(path + ".1"))
        for p in (path, path + ".1"):
            self.assertEqual(_mode(p), 0o600, p)


class StdioTests(unittest.TestCase):
    def test_missing_streams_go_to_devnull(self):
        with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            cli.prepare_stdio()
            try:
                self.assertEqual(sys.stdout.name, os.devnull)
                self.assertEqual(sys.stderr.name, os.devnull)
                print("✓ 中文")
                sys.stderr.write("✗\n")
            finally:
                sys.stdout.close()
                sys.stderr.close()

    def test_windows_replaces_unencodable_characters(self):
        raw = io.BytesIO()
        gbk = io.TextIOWrapper(raw, encoding="gbk", newline="\n")  # no CRLF translation on Windows
        with mock.patch.object(cli, "_WINDOWS", True), mock.patch.object(sys, "stdout", gbk), \
                mock.patch.object(sys, "stderr", io.StringIO()):
            cli.prepare_stdio()  # a StringIO has no reconfigure(); that is fine
            print("✓ 自检通过")
            gbk.flush()
        self.assertEqual(raw.getvalue().decode("gbk"), "? 自检通过\n")

    @unittest.skipIf(os.name == "nt", "checks the POSIX branch")
    def test_posix_streams_are_left_alone(self):
        stream = mock.Mock()
        with mock.patch.object(sys, "stdout", stream):
            cli.prepare_stdio()
        stream.reconfigure.assert_not_called()


class FakeKernel32:
    def __init__(self, handle=42):
        self.handle = handle
        self.calls = []

    def OpenProcess(self, access, inherit, pid):
        self.calls.append(("OpenProcess", access, inherit, pid))
        return self.handle

    def WaitForSingleObject(self, handle, ms):
        self.calls.append(("WaitForSingleObject", handle, ms))
        return 0

    def CloseHandle(self, handle):
        self.calls.append(("CloseHandle", handle))
        return 1


class WindowsCommandTests(unittest.TestCase):
    """Windows branches of the command line, run anywhere with the system calls replaced."""

    def watch(self, kernel, last_error=0):
        fired = threading.Event()
        with mock.patch.object(cli, "_WINDOWS", True), \
                mock.patch.object(cli, "_kernel32", return_value=kernel), \
                mock.patch.object(cli, "_last_error", return_value=last_error), \
                mock.patch.object(cli.os, "getppid", return_value=1234):
            cli._watch_parent(fired.set)
        return fired.wait(5)

    def test_watch_parent_waits_on_the_process_handle(self):
        k = FakeKernel32()
        self.assertTrue(self.watch(k))
        for _ in range(100):
            if ("CloseHandle", 42) in k.calls:
                break
            time.sleep(0.01)
        self.assertEqual(k.calls, [("OpenProcess", cli.SYNCHRONIZE, False, 1234),
                                   ("WaitForSingleObject", 42, cli.INFINITE),
                                   ("CloseHandle", 42)])
        self.assertEqual((cli.SYNCHRONIZE, cli.INFINITE), (0x00100000, 0xFFFFFFFF))

    def test_watch_parent_when_parent_is_gone_or_hidden(self):
        # No such process: the parent exited already.
        self.assertTrue(self.watch(FakeKernel32(handle=None), last_error=cli.ERROR_INVALID_PARAMETER))
        # Access denied: nothing to watch, nothing fired.
        k = FakeKernel32(handle=None)
        self.assertFalse(self.watch(k, last_error=5))
        self.assertEqual([c[0] for c in k.calls], ["OpenProcess"])
        # No ctypes support at all.
        with mock.patch.object(cli, "_WINDOWS", True), \
                mock.patch.object(cli, "_kernel32", side_effect=AttributeError("WinDLL")):
            self.assertIsNone(cli._parent_waiter(1234))

    def test_screen_clearing(self):
        with mock.patch.object(cli, "_WINDOWS", True), \
                mock.patch.object(cli, "_enable_vt", return_value=False), \
                mock.patch.object(cli.os, "system") as system:
            cli._screen_clearer()()
        system.assert_called_once_with("cls")
        buf = io.StringIO()
        with mock.patch.object(cli, "_WINDOWS", True), \
                mock.patch.object(cli, "_enable_vt", return_value=True), \
                mock.patch.object(cli.os, "system") as system, redirect_stdout(buf):
            cli._screen_clearer()()
        system.assert_not_called()
        self.assertEqual(buf.getvalue(), "\x1b[H\x1b[2J")
        # Without kernel32 (not Windows) enabling ANSI codes simply fails.
        with mock.patch.object(cli, "_kernel32", side_effect=AttributeError("WinDLL")):
            self.assertFalse(cli._enable_vt())

    def test_port_error_reasons(self):
        self.assertEqual(cli._port_error_reason(OSError(errno.EADDRINUSE, "in use")), "已被占用")
        with mock.patch.object(cli, "_WINDOWS", True):
            self.assertEqual(cli._port_error_reason(OSError(10013, "forbidden")), "已被占用或被系统保留")
        with mock.patch.object(cli, "_WINDOWS", False):
            self.assertIn("forbidden", cli._port_error_reason(OSError(10013, "forbidden")))

    def test_serve_reports_reserved_port(self):
        with tempfile.TemporaryDirectory() as d:
            args = cli.parse_args(["serve", "--demo", "--no-browser", "--port", "8800", "--data-dir", d])
            err = io.StringIO()
            with mock.patch.object(cli, "_WINDOWS", True), \
                    mock.patch.object(cli, "make_server", side_effect=OSError(10013, "forbidden")), \
                    redirect_stderr(err):
                self.assertEqual(cli.cmd_serve(args), 1)
            _reset_logging()
        self.assertIn("端口 8800 已被占用或被系统保留", err.getvalue())


def _reset_logging():
    logger = logging.getLogger("scpanel")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    logger.addHandler(logging.NullHandler())


def _env(home):
    env = dict(os.environ)
    env["SCPANEL_HOME"] = home
    env["PYTHONPATH"] = ROOT
    # Pipes on Windows use the ANSI code page unless told otherwise.
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class ProcessTests(unittest.TestCase):
    def test_snapshot_json_demo(self):
        with tempfile.TemporaryDirectory() as home:
            out = subprocess.run([sys.executable, "-m", "scpanel", "snapshot", "--demo", "--json"],
                                 cwd=ROOT, env=_env(home), capture_output=True, timeout=120, check=True)
            snap = json.loads(out.stdout.decode("utf-8"))
            self.assertTrue(snap["demo"])
            self.assertTrue(os.path.exists(os.path.join(home, "demo", "panel.db")))
            self.assertGreater(snap["node_mix"]["running"]["nodes"], 0)
            self.assertTrue({1, 2, 4, 8} <= {r["gpus"] for r in snap["node_mix"]["running"]["by_gpus"]})
            if sco_mod.tty_supported():
                self.assertGreater(snap["gpu"]["summary"]["gpus"], 0)
                self.assertIsNotNone(snap["gpu"]["round"])
            else:
                self.assertEqual(snap["gpu"]["reason"], "unsupported")
            self.assertTrue(os.path.exists(os.path.join(home, "demo", "panel.log")))

    def test_serve_announce(self):
        with tempfile.TemporaryDirectory() as home:
            proc = subprocess.Popen([sys.executable, "-m", "scpanel", "serve", "--demo", "--announce",
                                     "--no-browser", "--port", "0"], cwd=ROOT, env=_env(home),
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                ready = json.loads(proc.stdout.readline().decode("utf-8"))
                self.assertEqual(ready["event"], "ready")
                self.assertEqual(ready["url"], "http://127.0.0.1:%d/?t=%s" % (ready["port"], ready["token"]))
                with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % ready["port"], timeout=10) as r:
                    self.assertEqual(json.loads(r.read())["ok"], True)
                req = urllib.request.Request("http://127.0.0.1:%d/api/summary" % ready["port"],
                                             headers={"X-SCPanel-Token": ready["token"]})
                with urllib.request.urlopen(req, timeout=30) as r:
                    self.assertIn("title", json.loads(r.read()))
            finally:
                t0 = time.time()
                proc.terminate()
                rest, _ = proc.communicate(timeout=20)
            if os.name != "nt":
                # terminate() sends SIGTERM, which the panel handles by shutting down cleanly.
                # On Windows it is TerminateProcess, a hard kill with exit code 1.
                self.assertEqual(proc.returncode, 0)
            self.assertLess(time.time() - t0, 4)  # within the app shell's grace period
            self.assertEqual(rest, b"")  # nothing else on stdout after the ready line

    @unittest.skipIf(os.name == "nt", "uses a shell script as the browser")
    def test_serve_opens_the_browser_with_a_launch_code(self):
        with tempfile.TemporaryDirectory() as home:
            record = os.path.join(home, "opened.txt")
            browser = os.path.join(home, "browser.sh")
            with open(browser, "w", encoding="utf-8") as f:
                f.write('#!/bin/sh\nprintf "%%s" "$1" > "%s.tmp" && mv "%s.tmp" "%s"\n'
                        % (record, record, record))
            os.chmod(browser, stat.S_IRWXU)
            env = _env(home)
            env["BROWSER"] = browser
            proc = subprocess.Popen([sys.executable, "-m", "scpanel", "serve", "--demo", "--announce",
                                     "--port", "0"], cwd=ROOT, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                ready = json.loads(proc.stdout.readline().decode("utf-8"))
                deadline = time.time() + 30
                while not os.path.exists(record) and time.time() < deadline:
                    time.sleep(0.05)
                with open(record, encoding="utf-8") as f:
                    opened = f.read()
                base = "http://127.0.0.1:%d" % ready["port"]
                self.assertTrue(opened.startswith(base + "/?c="), opened)
                self.assertNotIn(ready["token"], opened)
                with urllib.request.urlopen(opened, timeout=10) as r:
                    self.assertIn('content="%s"' % ready["token"], r.read().decode("utf-8"))
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(opened, timeout=10)
                self.assertEqual(ctx.exception.code, 401)
                ctx.exception.close()
            finally:
                proc.terminate()
                proc.communicate(timeout=20)

    def test_busy_explicit_port_exits(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        try:
            with tempfile.TemporaryDirectory() as home:
                out = subprocess.run([sys.executable, "-m", "scpanel", "serve", "--demo", "--no-browser",
                                      "--port", str(port)], cwd=ROOT, env=_env(home), capture_output=True,
                                     timeout=120)
        finally:
            sock.close()
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("端口 %d 已被占用" % port, out.stderr.decode("utf-8"))
        self.assertNotIn(b"http://", out.stdout)


if __name__ == "__main__":
    unittest.main()
