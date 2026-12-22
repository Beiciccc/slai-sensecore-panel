import datetime
import errno
import io
import json
import logging
import os
import signal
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
from scpanel import __version__, analytics, paths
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
        a = cli.parse_args(["aoss-key", "--data-dir", "/tmp/x", "--profile", "work"])
        self.assertEqual((a.cmd, a.data_dir, a.profile, a.file), ("aoss-key", "/tmp/x", "work", None))

    def test_report_days(self):
        a = cli.parse_args(["--demo", "report"])
        self.assertEqual((a.cmd, a.demo, a.days), ("report", True, None))
        self.assertEqual(cli.parse_args(["report", "--days", "30"]).days, 30)
        for bad in ("0", "401", "-3", "x", "", "1.5"):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit):
                cli.parse_args(["report", "--days=" + bad])
            self.assertIn("天数是 1 到 400 的整数", err.getvalue())
        self.assertEqual((a.month, a.first, a.last), (None, None, None))
        self.assertEqual(cli.parse_args(["report", "--month", "2026-11"]).month, "2026-11")
        a = cli.parse_args(["report", "--from", "2026-12-14", "--to", "2026-12-20"])
        self.assertEqual((a.first, a.last), ("2026-12-14", "2026-12-20"))

    def test_help(self):
        """In short sentences, without parentheses and semicolons."""
        for command in ((), *((c,) for c in cli.COMMANDS)):
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit):
                cli.parse_args(list(command) + ["--help"])
            self.assertNotRegex(out.getvalue(), "[（）；]", command)

    def test_version(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["version"]), 0)
        self.assertEqual(buf.getvalue().strip(), "scpanel %s" % __version__)
        self.assertEqual(__version__, "1.0.0")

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
        snap = self.demo_snapshot()
        text, mine = cli.render_text(snap, 120, now=NOW), snap["summary"]["mine"]
        self.assertIn("\n所有人  在跑 ", text)
        self.assertIn("gpu-cluster-a", text)
        self.assertIn("演示数据", text)
        # Ends that do not overlap: a run is counted once.
        self.assertGreater(mine["reclaimed_24h"], mine["failed_24h"])
        self.assertIn("近 24 小时跑完 %d 个   被收回 %d 个   失败 %d 个\n" % (
            mine["finished_24h"], mine["reclaimed_24h"], mine["failed_24h"]), text)
        self.assertRegex(text, r"\nAFS     /L900000001 已用 [\d.]+ TB / [\d.]+ TB，\d+%\n")
        for word in ("疑似", "预计", "可能", "应用", "24h", "1卡", "运/排", "启动中 0 个", "（", "；", "None"):
            self.assertNotIn(word, text)
        self.assertRegex(text, r"\n集群 .* 在跑 张/个  在排队 张/个 .* 近 6 小时一半等  八成等 +要 1 张的闲时一般等")
        snap["summary"]["ws"]["starting_jobs"] = 2
        self.assertIn(" 张   启动中 2 个   活跃成员 ", cli.render_text(snap, 120, now=NOW))
        snap["afs"]["used_pct"] = None
        self.assertRegex(cli.render_text(snap, 120, now=NOW), r"\nAFS     .* TB\n")

    def test_the_standard_card(self):
        """A debug job on standard resources does not use the quota."""
        snap = self.demo_snapshot()
        held = [j for j in snap["jobs"] if j["mine"] and j["quota"] == "RESERVED" and "debug" not in j["cluster"]
                and j["phase"] == "running"]
        self.assertEqual(sum(j["gpus"] for j in held), 1)
        self.assertIn("   标准卡 1/1   ", cli.render_text(snap, 140, now=NOW))
        snap["jobs"].append(dict(held[0], name="pt-debug", cluster="debug-cluster-a"))
        self.assertIn("   标准卡 1/1   ", cli.render_text(snap, 140, now=NOW))
        snap["jobs"].remove(held[0])
        self.assertIn("   标准卡 0/1   ", cli.render_text(snap, 140, now=NOW))

    def project_rows(self, snap):
        lines = cli.render_text(snap, 140, now=NOW).splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith("我的项目"))
        return lines[at], lines[at + 1], lines[at + 2:at + 2 + len(snap["projects"])]

    def test_projects(self):
        snap = self.demo_snapshot()
        self.assertGreater(len(snap["projects"]), 3)
        title, head, rows = self.project_rows(snap)
        self.assertEqual(title, "我的项目 %d 个" % len(snap["projects"]))
        for p, row in zip(snap["projects"], rows):
            self.assertEqual(row.split(), (p["name"] + " %d/%d %d/%d %s — %d %d" % (
                p["running_gpus"], p["running_jobs"], p["queued_gpus"], p["queued_jobs"],
                analytics.hours_text(p["gpu_hours_24h"]),
                p["reclaimed_24h"], p["serving_gpus"])).split())
        self.assertIn("为它在跑的卡", head)
        # Without a shared pool every card works for its own project.
        snap.update(pool=None, projects=[dict(p, serving_gpus=None, util=71) for p in snap["projects"]])
        snap["projects"][0]["name"] = "一个名字很长很长很长的项目"
        title, head, rows = self.project_rows(snap)
        self.assertNotIn("为它在跑的卡", head)
        self.assertTrue(rows[0].startswith("  一个名字很长很长… "), rows[0])
        self.assertIn(" 71% ", rows[0])
        snap["projects"] = []
        self.assertNotIn("我的项目", cli.render_text(snap, 140, now=NOW))

    def test_columns(self):
        self.assertEqual([cli._clip("项目名字", n) for n in (8, 7, 6, 5, 1)], ["项目名字", "项目名…", "项目…", "项目…", "…"])
        self.assertEqual(cli._table([("项目", 6), ("卡", 4)], [["甲", 5], ["ab", "—"]]), ["项目  卡  ", "甲    5   ", "ab    —   "])
        # A value that is wider than its column does not run into the next one.
        self.assertEqual(cli._table([("a", 4), ("b", 3)], [["1.25", 5], ["7", "一二"]]), ["a    b    ", "1.25 5    ", "7    一二 "])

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
        self.assertRegex(node, r"\d 张×\d")
        gpu_line = next(line for line in text.splitlines() if line.startswith("显卡"))
        self.assertRegex(gpu_line, r"^显卡    平均利用率 \d+%   显存平均占 \d+%   读了 \d+ 张，")
        snap["gpu"]["summary"].update(low_gpus=5, idle_gpus=2)
        self.assertIn("   5 张没在算，其中 2 张空着", cli.render_text(snap, 140, now=NOW))
        snap["gpu"]["reason"] = "disabled"
        self.assertIn("显卡    在设置里关掉了“读显卡”\n", cli.render_text(snap, 140, now=NOW))
        snap["gpu"]["reason"] = "unsupported"
        self.assertIn("本平台暂不支持显卡采样", cli.render_text(snap, 140, now=NOW))
        snap["config"]["user_name"] = ""
        self.assertNotIn("节点    在跑", cli.render_text(snap, 140, now=NOW))

    def test_aoss_lines(self):
        snap = self.demo_snapshot()
        self.assertTrue(snap["aoss"]["enabled"])
        snap["aoss"]["buckets"][0]["scan"] = {"total_bytes": 3 * 1024 ** 4, "objects": 12345, "truncated": True,
                                              "finished_at": NOW - 120}
        snap["aoss"]["buckets"][1].update(scan=snap["aoss"]["buckets"][0]["scan"], error={"kind": "denied", "label": "被拒绝"},
                                          **{"pass": {"objects": 40000}})
        lines = [line for line in cli.render_text(snap, 140, now=NOW).splitlines()
                 if line.startswith("AOSS") or line.startswith("        demo-")]
        self.assertEqual(lines[0], "AOSS    demo-bucket  至少 3 TB / 12,345 个对象，2 分钟前")
        self.assertEqual(lines[1], "        demo-archive  至少 3 TB / 12,345 个对象，2 分钟前  第一遍还没列完  ✗ 被拒绝")
        snap["aoss"]["enabled"] = False
        self.assertNotIn("AOSS", cli.render_text(snap, 140, now=NOW))
        self.assertEqual(cli._bytes(1536), "1.5 KB")
        self.assertEqual(cli._bytes(0), "0 B")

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
        self.assertIn(" 2 份 MIG 闲时 ", mig)
        self.assertTrue(mig.endswith("等了 10 分钟"), mig)
        self.assertIn(" 4 张标准 ", next(line for line in lines if "pt-gpu00001" in line))
        self.assertIn("\n我在跑和在排队的任务 2 个\n", text)
        many = dict(snap, jobs=[dict(snap["jobs"][1], name="pt-gpu%05d" % i) for i in range(17)])
        self.assertIn("pt-gpu00014 ", cli.render_text(many, 120, now=NOW))
        self.assertIn("  还有 2 个\n", cli.render_text(many, 120, now=NOW))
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
    env["SCPANEL_NATIVE_NOTIFY"] = "1"  # nothing appears on the screen of whoever runs the tests
    # Pipes on Windows use the ANSI code page unless told otherwise.
    env["PYTHONIOENCODING"] = "utf-8"
    return env


AKID = "AKIDEXAMPLE"
SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"


class AossKeyTests(unittest.TestCase):
    """``aoss-key`` asks with getpass (no echo), writes a 0600 file and prints only its path."""

    def test_a_config_file_that_cannot_be_read(self):
        """Half a file, or thousands of brackets, which break the parser itself: the settings are then the usual ones."""
        with tempfile.TemporaryDirectory() as d:
            for text in ("{", "[" * 100000):
                with open(os.path.join(d, "config.json"), "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(cli._config_on_disk(d)["aoss"]["profile"], "default")

    def run_cli(self, argv, answers):
        out, err = io.StringIO(), io.StringIO()
        side = answers if isinstance(answers, BaseException) or callable(answers) else list(answers)
        with mock.patch("getpass.getpass", side_effect=side) as gp, \
                mock.patch("builtins.input", side_effect=AssertionError("input() echoes")), \
                redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue(), gp

    def test_writes_a_private_file_without_echo(self):
        from scpanel import aoss
        with tempfile.TemporaryDirectory() as d:
            code, out, err, gp = self.run_cli(["aoss-key", "--data-dir", d], [" %s " % AKID, SECRET])
            self.assertEqual(code, 0, err)
            path = os.path.join(d, "aoss_credentials")
            self.assertIn(path, out)
            self.assertEqual(gp.call_count, 2)
            for text in (out, err):
                self.assertNotIn(AKID, text)
                self.assertNotIn(SECRET, text)
            creds = aoss.load_credentials(path)
            self.assertEqual((creds.key_id, creds.secret), (AKID, SECRET))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            self.assertIn("“设置 → 对象存储”里打开“扫描存储桶”", out)  # AOSS is still off in this data directory
            self.assertFalse(os.path.exists(os.path.join(d, "config.json")))  # nothing else written
            # A second profile keeps the first; a profile other than the configured one is pointed out.
            code, out, _, _ = self.run_cli(["aoss-key", "--data-dir", d, "--profile", "work"], ["AKIDWORK", "s2"])
            self.assertEqual(code, 0)
            self.assertIn("“凭据里的一节”是 default", out)
            self.assertEqual(aoss.load_credentials(path).secret, SECRET)
            self.assertEqual(aoss.load_credentials(path, "work").secret, "s2")

    def test_uses_the_configured_file_and_profile(self):
        from scpanel import aoss
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "keys", "aoss.ini")
            os.makedirs(os.path.dirname(target))
            with open(os.path.join(d, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"aoss": {"enabled": True, "buckets": ["demo-bucket"], "credentials_file": target,
                                    "profile": "lab"}}, f)
            code, out, err, _ = self.run_cli(["aoss-key", "--data-dir", d], [AKID, SECRET])
            self.assertEqual(code, 0, err)
            self.assertEqual(aoss.load_credentials(target, "lab").key_id, AKID)
            self.assertIn("10 秒内", out)

    def test_refusals_write_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "aoss_credentials")
            for answers in (["", ""], [AKID, ""], ["has space", SECRET], [AKID, "中文"]):
                code, out, err, _ = self.run_cli(["aoss-key", "--data-dir", d], answers)
                self.assertEqual(code, 1, answers)
                self.assertIn("什么都没有写", err)
                self.assertFalse(os.path.exists(path))
                self.assertNotIn(SECRET, out + err)
            code, _, err, _ = self.run_cli(["aoss-key", "--data-dir", d], KeyboardInterrupt())
            self.assertEqual(code, 1)
            self.assertIn("已取消", err)
            code, _, err, _ = self.run_cli(["aoss-key", "--data-dir", d, "--profile", "bad/name"], [])
            self.assertEqual(code, 2)
            code, _, err, _ = self.run_cli(["aoss-key", "--file", os.path.join(d, "nope", "c")], [])
            self.assertEqual(code, 1)
            self.assertIn("不存在", err)
            with open(path, "w", encoding="utf-8") as f:
                f.write("not an ini file\n")
            code, _, err, gp = self.run_cli(["aoss-key", "--data-dir", d], [AKID, SECRET])
            self.assertEqual(code, 1)
            self.assertEqual(gp.call_count, 0)  # refused before asking
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "not an ini file\n")

    def test_refuses_when_input_would_show(self):
        import getpass
        import warnings

        def echoing(prompt):
            # What getpass does where it cannot turn echo off (an IDE console, redirected stdin).
            warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
            return AKID
        with tempfile.TemporaryDirectory() as d:
            code, out, err, gp = self.run_cli(["aoss-key", "--data-dir", d], echoing)
            self.assertEqual(code, 1)
            self.assertIn("无法隐藏输入", err)
            self.assertIn("什么都没有写", err)
            self.assertEqual(gp.call_count, 1)
            self.assertFalse(os.path.exists(os.path.join(d, "aoss_credentials")))
            self.assertNotIn(AKID, out + err)

    @unittest.skipUnless(os.name == "posix", "a session without a controlling terminal")
    def test_refuses_without_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.run([sys.executable, "-m", "scpanel", "aoss-key", "--data-dir", d], cwd=ROOT,
                                  env=_env(d), input=("%s\n%s\n" % (AKID, SECRET)).encode("ascii"),
                                  capture_output=True, timeout=60, start_new_session=True)
            out, err = proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")
            self.assertEqual(proc.returncode, 1, err)
            self.assertIn("无法隐藏输入", err)
            self.assertFalse(os.path.exists(os.path.join(d, "aoss_credentials")))
            self.assertNotIn(SECRET, out + err)

    def test_points_out_a_file_the_panel_does_not_read(self):
        from scpanel import aoss
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "config.json"), "w", encoding="utf-8") as f:
                json.dump({"aoss": {"enabled": True, "buckets": ["demo-bucket"]}}, f)
            other = os.path.join(d, "keys.ini")
            code, out, err, _ = self.run_cli(["aoss-key", "--data-dir", d, "--file", other], [AKID, SECRET])
            self.assertEqual(code, 0, err)
            self.assertEqual(aoss.load_credentials(other).key_id, AKID)
            self.assertIn("面板读取的凭据文件是 %s" % os.path.join(d, "aoss_credentials"), out)
            self.assertIn("“凭据文件”改成 %s" % other, out)
            self.assertNotIn("10 秒内", out)
            # The panel's own file, named with --file: the same file, so the panel picks it up.
            code, out, _, _ = self.run_cli(["aoss-key", "--data-dir", d, "--file", os.path.join(d, "aoss_credentials")],
                                           [AKID, SECRET])
            self.assertEqual(code, 0)
            self.assertNotIn("面板读取的凭据文件是", out)
            self.assertIn("10 秒内", out)
            self.assertIn("立即扫描", out)

    def test_keeps_comments_and_refuses_large_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "aoss_credentials")
            with open(path, "w", encoding="utf-8") as f:
                f.write("# my notes\n[work]\naws_access_key_id = W\naws_secret_access_key = w\n")
            code, out, err, _ = self.run_cli(["aoss-key", "--data-dir", d], [AKID, SECRET])
            self.assertEqual(code, 0, err)
            with open(path, encoding="utf-8") as f:
                self.assertTrue(f.read().startswith("# my notes\n[work]\n"))
            from scpanel import aoss
            with open(path, "w", encoding="utf-8") as f:
                f.write("[default]\n" + "#" * (aoss.MAX_CREDENTIALS_FILE + 1))
            code, _, err, gp = self.run_cli(["aoss-key", "--data-dir", d], [AKID, SECRET])
            self.assertEqual(code, 1)
            self.assertEqual(gp.call_count, 0)
            self.assertIn("超过 1024 KB", err)


class ReportTests(unittest.TestCase):
    """The command "report"; build() makes everything as for the other commands."""

    def run_report(self, *args, **settings):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"SCPANEL_HOME": d}):
            demo = "--demo" in args
            if settings:
                ConfigStore(os.path.join(d, "config.json")).update(dict({"pool": {"enabled": False}}, **settings))
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err), mock.patch.object(cli, "build", self.build):
                code = cli.main(["report"] + list(args))
            self.store.close()
            self.assertEqual(self.collector.stats["cycles"], 1 if demo or settings else 0)
            for h in list(logging.getLogger("scpanel").handlers):
                logging.getLogger("scpanel").removeHandler(h)
                h.close()
        return code, out.getvalue(), err.getvalue()

    def build(self, args):
        from scpanel import runtime
        with mock.patch.object(runtime, "Sco", BrokenSco):
            built = runtime.build(args)
        self.store, self.collector = built[2], built[5]
        return built

    def test_demo(self):
        code, out, err = self.run_report("--demo", "--days", "3")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("# 算力小结"), out[:40])
        self.assertIn("Agent RL", out)
        self.assertNotRegex(out, r"L\d{9}")

    def test_a_month_or_some_days(self):
        today = datetime.date.today()
        first, last = (today - datetime.timedelta(n) for n in (9, 3))
        code, out, err = self.run_report("--demo", "--from", first.isoformat(), "--to", last.isoformat())
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("# 算力小结：%s 至 %s\n" % (first.isoformat()[5:], last.isoformat()[5:])), out[:40])
        last = today.replace(day=1) - datetime.timedelta(1)
        code, out, err = self.run_report("--demo", "--month", last.isoformat()[:7])
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith("# 算力小结：%d 月\n" % last.month), out[:40])

    def test_days_that_cannot_be(self):
        for args in (("--month", "2026-13"), ("--from", "2026-12-14"), ("--from", "2026-12-20", "--to", "2026-12-14")):
            err = io.StringIO()
            with redirect_stderr(err), mock.patch.object(cli, "build", side_effect=AssertionError("too early")):
                self.assertEqual(cli.main(["report"] + list(args)), 2, args)
            self.assertRegex(err.getvalue(), "。\n$")
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as d, redirect_stderr(err):  # the last month there is
            self.assertEqual(cli.main(["report", "--demo", "--data-dir", d, "--month", "9999-12"]), 2)
            self.assertEqual(os.listdir(d), [])
        self.assertEqual(err.getvalue(), "这些天还没到。\n")

    def test_one_way_to_name_the_days(self):
        """What is asked for and not heeded would look like an answer."""
        month, pair = ("--month", "2026-11"), ("--from", "2026-12-14", "--to", "2026-12-20")
        for args in (("--days", "3") + month, ("--days", "3") + pair, month + pair, ("--days", "3", "--to", "2026-12-20")):
            err = io.StringIO()
            with redirect_stderr(err), mock.patch.object(cli, "build", side_effect=AssertionError("too early")):
                self.assertEqual(cli.main(["report"] + list(args)), 2, args)
            self.assertEqual(err.getvalue(), "--days、--month 和一对 --from、--to 只能用一种。\n")

    def test_not_set_up(self):
        code, out, err = self.run_report()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("还没有设置工作空间和账号", err)

    def test_without_an_answer_of_the_platform(self):
        code, out, err = self.run_report(workspace="demo-ws", user_name="L900000001")
        self.assertEqual(code, 0)
        self.assertEqual(err, "取不到活跃任务。连不上。报告按面板已有的记录写成，它还一次都没有取到过。\n")
        self.assertTrue(out.startswith("# 算力小结"))

    def test_a_look_is_not_worth_a_notification(self):
        self.run_report("--demo")
        self.assertIsNone(self.collector.notifier)


class DoctorTests(unittest.TestCase):
    def test_not_signed_in(self):
        from scpanel import runtime
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runtime, "Sco", SignedOutSco), redirect_stdout(out):
            ConfigStore(os.path.join(d, "config.json")).update({"workspace": "demo-ws", "user_name": "L900000001"})
            self.assertEqual(cli.main(["doctor", "--data-dir", d]), 1)
            for h in list(logging.getLogger("scpanel").handlers):
                logging.getLogger("scpanel").removeHandler(h)
                h.close()
        text = out.getvalue()
        self.assertIn("✗ sco 已登录：平台不认这个 AccessKey：401 Unauthorized\n  先在终端里运行 sco init，填上 AccessKey\n", text)
        self.assertEqual((text.count("401"), text.count("sco init")), (1, 1))  # one reason, told once
        self.assertIn("有 1 项检查未通过", text)


class BrokenSco(FakeSco):
    """A sco that never reaches the platform."""
    is_demo = False

    def __init__(self, path, profile):
        FakeSco.__init__(self)

    def _exec(self, args, timeout):
        raise sco_mod.ScoError("network", "连不上")


class SignedOutSco(BrokenSco):
    def executable(self):
        return "/fake/sco"

    def _exec(self, args, timeout):
        if args[:1] == ["version"]:
            return 0, "", "Version: v0.0.1\n"
        raise sco_mod.ScoError("auth", "401 Unauthorized")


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
            states = {b["spec"]: b["state"] for b in snap["aoss"]["buckets"]}
            self.assertEqual(states, {"demo-bucket": "ok", "demo-archive": "ok", "demo-locked": "error"})
            self.assertTrue(snap["aoss"]["buckets"][1]["scan"]["truncated"])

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

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_serve_when_the_terminal_is_closed(self):
        for at_start in (signal.SIG_DFL, signal.SIG_IGN):  # the second one is nohup
            with tempfile.TemporaryDirectory() as home:
                proc = subprocess.Popen([sys.executable, "-m", "scpanel", "serve", "--demo", "--announce",
                                         "--no-browser", "--port", "0"], cwd=ROOT, env=_env(home),
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        preexec_fn=lambda: signal.signal(signal.SIGHUP, at_start))
                try:
                    ready = json.loads(proc.stdout.readline().decode("utf-8"))
                    proc.send_signal(signal.SIGHUP)
                    if at_start == signal.SIG_IGN:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            proc.wait(timeout=1)
                        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % ready["port"], timeout=10) as r:
                            self.assertEqual(r.status, 200)
                        proc.terminate()
                    proc.communicate(timeout=20)
                finally:
                    proc.kill()
                    proc.communicate()
            self.assertEqual(proc.returncode, 0)  # it has closed the open logs and the database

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
