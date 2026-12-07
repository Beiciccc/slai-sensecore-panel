import io
import json
import logging
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from contextlib import redirect_stdout

from _util import NOW, ROOT

from scpanel import __main__ as cli
from scpanel import paths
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
        self.assertEqual(buf.getvalue().strip(), "scpanel 0.1.0")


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
        with open(path, "w") as f:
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


def _env(home):
    env = dict(os.environ)
    env["SCPANEL_HOME"] = home
    env["PYTHONPATH"] = ROOT
    return env


class ProcessTests(unittest.TestCase):
    def test_snapshot_json_demo(self):
        with tempfile.TemporaryDirectory() as home:
            out = subprocess.run([sys.executable, "-m", "scpanel", "snapshot", "--demo", "--json"],
                                 cwd=ROOT, env=_env(home), capture_output=True, timeout=120, check=True)
            snap = json.loads(out.stdout.decode("utf-8"))
            self.assertTrue(snap["demo"])
            self.assertTrue(os.path.exists(os.path.join(home, "demo", "panel.db")))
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
            self.assertEqual(proc.returncode, 0)
            self.assertLess(time.time() - t0, 4)  # within the app shell's grace period
            self.assertEqual(rest, b"")  # nothing else on stdout after the ready line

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
