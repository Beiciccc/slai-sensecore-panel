import json
import os
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock

from _util import fixture_text

from scpanel import sco as sco_mod
from scpanel.sco import (ACTIVE_FILTER, ScoError, Sco, check_command, classify_error, parse_afs,
                         parse_cci, parse_jobs_output, parse_size, parse_table_time, parse_workers)


class ScriptedSco(Sco):
    """Sco whose process execution is answered by a function; records every call."""

    def __init__(self, responder=None, **kw):
        Sco.__init__(self, path="/nonexistent/sco", **kw)
        self.calls = []
        self.responder = responder or (lambda args: (0, "", ""))

    def _exec(self, args, timeout):
        self.calls.append(list(args))
        return self.responder(args)


def _opt(args, name):
    for a in args:
        if a.startswith("--%s=" % name):
            return a.split("=", 1)[1]
    return None


def paged_responder(jobs, too_large_if=None):
    def respond(args):
        size = int(_opt(args, "page-size"))
        page = int(_opt(args, "page-token"))
        if too_large_if and too_large_if(size, page):
            return 70, "", fixture_text("error_429.json")
        chunk = jobs[(page - 1) * size: page * size]
        if not chunk:
            return 0, "No jobs found\n", ""
        return 0, json.dumps(chunk), ""
    return respond


def fake_jobs(n, prefix="pt-"):
    return [{"name": "%s%06d" % (prefix, i), "state": "RUNNING"} for i in range(n)]


class AllowlistTests(unittest.TestCase):
    FORBIDDEN = [
        ["acp", "jobs", "delete", "pt-abc"],
        ["acp", "jobs", "create"],
        ["acp", "jobs", "stop", "pt-abc"],
        ["acp", "jobs", "start", "pt-abc"],
        ["acp", "jobs", "restart", "pt-abc"],
        ["acp", "jobs", "update", "pt-abc"],
        ["acp", "jobs", "copy", "pt-abc"],
        ["acp", "jobs", "exec", "pt-abc"],
        ["acp", "jobs", "stream-logs", "pt-abc"],
        ["cci", "apps", "delete", "app-1"],
        ["cci", "apps", "start", "app-1"],
        ["afs", "volume", "list"],
        ["config", "list"],
        ["config", "get", "access_key"],
        ["init"],
        ["update"],
        ["uninstall"],
        ["acp", "jobs", "list", "--debug"],
        ["acp", "jobs", "list", "--debug=true"],
        ["version", "--debug"],
        ["--profile", "x", "acp", "jobs", "list"],
        ["acp", "jobs"],
        [],
    ]

    def test_forbidden_commands_raise_before_any_process(self):
        for args in self.FORBIDDEN:
            s = ScriptedSco()
            with mock.patch("subprocess.Popen") as popen:
                with self.assertRaises(ScoError) as ctx:
                    s.run(args)
                popen.assert_not_called()
            self.assertEqual(ctx.exception.kind, "forbidden_command", args)
            self.assertEqual(s.calls, [], args)

    def test_real_runner_never_spawns_for_forbidden(self):
        s = Sco(path="/bin/echo")
        with mock.patch("subprocess.Popen") as popen:
            for args in (["acp", "jobs", "delete", "x"], ["config", "list"], ["init"]):
                with self.assertRaises(ScoError) as ctx:
                    s.run(args)
                self.assertEqual(ctx.exception.kind, "forbidden_command")
            popen.assert_not_called()

    def test_non_list_arguments_rejected(self):
        for bad in ("acp jobs list", None, ("acp", 1)):
            with self.assertRaises(ScoError) as ctx:
                check_command(bad)
            self.assertEqual(ctx.exception.kind, "forbidden_command")

    def test_allowed_commands(self):
        for args in (["acp", "jobs", "list", "--workspace-name=demo-ws"],
                     ["acp", "jobs", "describe", "pt-abc", "--workspace-name=demo-ws"],
                     ["acp", "jobs", "get-workers", "pt-abc", "--workspace-name=demo-ws"],
                     ["cci", "apps", "list", "-w", "demo-ws"],
                     ["afs", "dir-quota", "list", "-i", "x", "-d", "/y"],
                     ["version"]):
            check_command(args)

    def test_job_names_validated_before_call(self):
        s = ScriptedSco()
        for name in ("--debug", "-x", "Bad_Name", "", "a" * 70, "pt-abc;rm"):
            with self.assertRaises(ScoError):
                s.describe_job("demo-ws", name)
            with self.assertRaises(ScoError):
                s.get_workers("demo-ws", name)
        self.assertEqual(s.calls, [])

    def test_profile_appended(self):
        s = ScriptedSco(lambda a: (0, "No jobs found\n", ""), profile="team")
        s.list_jobs("demo-ws")
        self.assertEqual(s.calls[0][-1], "--profile=team")

    def test_values_cannot_smuggle_debug_flag(self):
        s = ScriptedSco(lambda a: (0, "", ""))
        for call in (lambda: s.afs_dir_quota("1111", "--debug"),
                     lambda: s.list_cci_apps("--debug")):
            with self.assertRaises(ScoError) as ctx:
                call()
            self.assertEqual(ctx.exception.kind, "forbidden_command")
        s.profile = "--debug"
        with self.assertRaises(ScoError) as ctx:
            s.list_jobs("demo-ws")
        self.assertEqual(ctx.exception.kind, "forbidden_command")
        self.assertEqual(s.calls, [])


class ErrorTests(unittest.TestCase):
    def test_classify(self):
        cases = {
            json.loads(fixture_text("error_429.json"))["message"]: "too_large",
            json.loads(fixture_text("error_404.json"))["message"]: "not_found",
            "Error: failed to list jobs: 429 Too Many Requests": "rate_limited",
            "401 Unauthorized": "auth",
            "invalid AccessKey id": "auth",
            "signature does not match": "auth",
            "403 Forbidden": "auth",
            "context deadline exceeded": "timeout",
            "500 Internal Server Error": "server",
        }
        for msg, kind in cases.items():
            self.assertEqual(classify_error(msg), kind, msg)

    def test_error_json_on_stderr(self):
        s = ScriptedSco(lambda a: (70, "", fixture_text("error_404.json")))
        with self.assertRaises(ScoError) as ctx:
            s.describe_job("demo-ws", "pt-missing")
        self.assertEqual(ctx.exception.kind, "not_found")

    def test_error_json_on_stdout(self):
        s = ScriptedSco(lambda a: (1, fixture_text("error_429.json"), ""))
        with self.assertRaises(ScoError) as ctx:
            s.run(["acp", "jobs", "list", "--workspace-name=w"])
        self.assertEqual(ctx.exception.kind, "too_large")

    def test_nonzero_exit_without_json(self):
        s = ScriptedSco(lambda a: (2, "", "something broke\n"))
        with self.assertRaises(ScoError) as ctx:
            s.run(["version"])
        self.assertEqual(ctx.exception.kind, "server")
        self.assertIn("something broke", ctx.exception.message)

    def test_version_banner_on_stderr(self):
        s = ScriptedSco(lambda a: (0, "\nRegistry releases:\nVERSION   MARKERS\n",
                                   "Version: 2.0.5\nGit Commit: abc\n"))
        self.assertEqual(s.version(), "2.0.5")
        s = ScriptedSco(lambda a: (0, "sco 1.2.3\n", ""))
        self.assertEqual(s.version(), "sco 1.2.3")

    def test_stderr_notice_ignored(self):
        s = ScriptedSco(lambda a: (0, "No jobs found\n", "A new version is available. Run sco update\n"))
        self.assertEqual(s.list_jobs("demo-ws"), [])

    @unittest.skipIf(os.name == "nt", "uses a shell script as sco")
    def test_timeout_kills_process(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "slow-sco")
            with open(script, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nsleep 30\n")
            os.chmod(script, stat.S_IRWXU)
            s = Sco(path=script, timeout=1)
            t0 = time.time()
            with self.assertRaises(ScoError) as ctx:
                s.version()
            self.assertEqual(ctx.exception.kind, "timeout")
            self.assertLess(time.time() - t0, 10)

    def test_not_installed(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"HOME": d, "USERPROFILE": d, "PATH": d}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("SCO_PATH", None)
                os.environ.pop("SCO_HOME", None)
                s = Sco(path="")
                with self.assertRaises(ScoError) as ctx:
                    s.version()
        self.assertEqual(ctx.exception.kind, "not_installed")

    @unittest.skipIf(os.name == "nt", "uses a shell script as sco")
    def test_sco_runs_with_utc_time_zone(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "sco")
            with open(script, "w", encoding="utf-8") as f:
                f.write('#!/bin/sh\necho "Version: tz-$TZ" >&2\n')
            os.chmod(script, stat.S_IRWXU)
            with mock.patch.dict(os.environ, {"TZ": "Asia/Shanghai"}):
                self.assertEqual(Sco(path=script).version(), "tz-UTC")

    @unittest.skipIf(os.name == "nt", "uses a shell script as sco")
    def test_kill_all_stops_running_calls(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "sco")
            with open(script, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nsleep 30\necho done\n")  # the shell has a child: kill the group
            os.chmod(script, stat.S_IRWXU)
            s = Sco(path=script, timeout=60)
            errors = []

            def call():
                try:
                    s.version()
                except ScoError as e:
                    errors.append(e)

            threads = [threading.Thread(target=call) for _ in range(2)]
            for t in threads:
                t.start()
            deadline = time.time() + 10
            while len(s._procs) < 2 and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(s._procs), 2)
            t0 = time.time()
            self.assertEqual(s.kill_all(), 2)
            for t in threads:
                t.join(10)
            self.assertLess(time.time() - t0, 5)
            self.assertEqual(len(errors), 2)
            self.assertEqual(s._procs, set())
            # No new process is started afterwards.
            with mock.patch("subprocess.Popen") as popen:
                with self.assertRaises(ScoError):
                    s.version()
                self.assertFalse(popen.called)

    def test_find_executable_order(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "my-sco")
            with open(exe, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(exe, stat.S_IRWXU)
            with mock.patch.dict(os.environ, {"SCO_PATH": exe, "HOME": d, "PATH": d}):
                self.assertEqual(sco_mod.find_executable(""), exe)
                self.assertEqual(sco_mod.find_executable(exe), exe)


def _make_exe(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\n")
    os.chmod(path, stat.S_IRWXU)
    return path


class FindExecutableTests(unittest.TestCase):
    def test_search_order_with_real_files(self):
        name = "sco.exe" if os.name == "nt" else "sco"
        with tempfile.TemporaryDirectory() as d:
            configured = _make_exe(os.path.join(d, "configured", name))
            from_env = _make_exe(os.path.join(d, "env", name))
            sco_home = os.path.join(d, "scohome")
            in_sco_home = _make_exe(os.path.join(sco_home, "bin", name))
            home = os.path.join(d, "home")
            in_home = _make_exe(os.path.join(home, ".sco", "bin", name))
            on_path = _make_exe(os.path.join(d, "path", name))
            env = {"SCO_PATH": from_env, "SCO_HOME": sco_home, "HOME": home, "USERPROFILE": home,
                   "PATH": os.path.dirname(on_path)}
            with mock.patch.dict(os.environ, env):
                find = sco_mod.find_executable
                self.assertEqual(find(configured), configured)
                self.assertEqual(find(os.path.join(d, "missing", name)), from_env)
                os.remove(from_env)
                self.assertEqual(find(""), in_sco_home)
                os.remove(in_sco_home)
                self.assertEqual(find(""), in_home)
                os.remove(in_home)
                self.assertEqual(os.path.normcase(find("")), os.path.normcase(on_path))
                os.remove(on_path)
                self.assertIsNone(find(""))

    def test_candidates_on_posix(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/u"}):
            env = {"SCO_PATH": "/opt/sco", "SCO_HOME": "/srv/sco", "HOME": "/home/other"}
            self.assertEqual(sco_mod.sco_candidates("/cfg/sco", env, windows=False), [
                "/cfg/sco", "/opt/sco", os.path.join("/srv/sco", "bin", "sco"),
                os.path.join(os.path.expanduser("~"), ".sco", "bin", "sco")])
            # %HOME% is a Windows-only location; on POSIX it is the home directory anyway.
            self.assertEqual(sco_mod.sco_candidates("", {}, windows=False),
                             [os.path.join(os.path.expanduser("~"), ".sco", "bin", "sco")])

    def test_candidates_on_windows(self):
        profile = os.path.expanduser("~")
        env = {"SCO_PATH": "C:\\tools\\sco.exe", "SCO_HOME": "D:\\sco", "HOME": "E:\\home"}
        self.assertEqual(sco_mod.sco_candidates("", env, windows=True), [
            "C:\\tools\\sco.exe",
            os.path.join("D:\\sco", "bin", "sco.exe"),
            os.path.join(profile, ".sco", "bin", "sco.exe"),
            os.path.join("E:\\home", ".sco", "bin", "sco.exe")])
        # Without HOME, or with HOME equal to the profile folder, the location appears once.
        self.assertEqual(sco_mod.sco_candidates("", {}, windows=True),
                         [os.path.join(profile, ".sco", "bin", "sco.exe")])
        self.assertEqual(sco_mod.sco_candidates("", {"HOME": profile}, windows=True),
                         [os.path.join(profile, ".sco", "bin", "sco.exe")])

    def test_windows_looks_for_sco_exe_on_path(self):
        with mock.patch.object(sco_mod, "_WINDOWS", True), \
                mock.patch.object(sco_mod, "sco_candidates", return_value=[]), \
                mock.patch.object(sco_mod.shutil, "which", return_value=None) as which:
            self.assertIsNone(sco_mod.find_executable(""))
        which.assert_called_once_with("sco.exe")


class FakeProc:
    def __init__(self, pid=4242):
        self.pid = pid
        self.returncode = 0
        self.killed = 0

    def communicate(self, timeout=None):
        return b"Version: 1.0\n", b""

    def kill(self):
        self.killed += 1


class WindowsProcessTests(unittest.TestCase):
    """The Windows branches, run anywhere with the process calls replaced."""

    def test_exec_hides_console_and_uses_new_process_group(self):
        proc = FakeProc()
        with mock.patch.object(sco_mod, "_WINDOWS", True), \
                mock.patch.object(Sco, "executable", return_value="C:\\sco\\sco.exe"), \
                mock.patch.object(sco_mod.subprocess, "Popen", return_value=proc) as popen:
            rc, out, err = Sco()._exec(["version"], 10)
        self.assertEqual((rc, out), (0, "Version: 1.0\n"))
        args, kwargs = popen.call_args
        self.assertEqual(args[0], ["C:\\sco\\sco.exe", "version"])
        self.assertEqual(kwargs["creationflags"],
                         sco_mod.CREATE_NO_WINDOW | sco_mod.CREATE_NEW_PROCESS_GROUP)
        self.assertEqual(sco_mod.CREATE_NO_WINDOW, 0x08000000)
        self.assertEqual(sco_mod.CREATE_NEW_PROCESS_GROUP, 0x00000200)
        self.assertNotIn("start_new_session", kwargs)
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["env"]["TZ"], "UTC")

    @unittest.skipIf(os.name == "nt", "checks the POSIX branch")
    def test_exec_on_posix_starts_new_session(self):
        with mock.patch.object(Sco, "executable", return_value="/opt/sco"), \
                mock.patch.object(sco_mod.subprocess, "Popen", return_value=FakeProc()) as popen:
            Sco()._exec(["version"], 10)
        kwargs = popen.call_args[1]
        self.assertTrue(kwargs["start_new_session"])
        self.assertNotIn("creationflags", kwargs)

    def test_signal_kills_the_process_tree_with_taskkill(self):
        proc = FakeProc(pid=777)
        done = mock.Mock(returncode=0)
        with mock.patch.object(sco_mod, "_WINDOWS", True), \
                mock.patch.object(sco_mod, "_system_tool", return_value="taskkill.exe"), \
                mock.patch.object(sco_mod.subprocess, "run", return_value=done) as run:
            Sco._signal(proc)
        self.assertEqual(proc.killed, 0)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["taskkill.exe", "/F", "/T", "/PID", "777"])
        self.assertEqual(kwargs["creationflags"], sco_mod.CREATE_NO_WINDOW)
        self.assertEqual(kwargs["timeout"], 5)
        self.assertEqual(kwargs["stdin"], sco_mod.subprocess.DEVNULL)
        self.assertNotIn("shell", kwargs)

    def test_signal_falls_back_to_kill(self):
        failures = [mock.Mock(returncode=128), OSError("no taskkill"),
                    sco_mod.subprocess.TimeoutExpired("taskkill", 5)]
        for failure in failures:
            proc = FakeProc()
            kw = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
            with mock.patch.object(sco_mod, "_WINDOWS", True), \
                    mock.patch.object(sco_mod.subprocess, "run", **kw):
                Sco._signal(proc)
            self.assertEqual(proc.killed, 1, failure)
        # A process that is gone already does not raise.
        proc = FakeProc()
        proc.kill = mock.Mock(side_effect=OSError("gone"))
        with mock.patch.object(sco_mod, "_WINDOWS", True), \
                mock.patch.object(sco_mod, "taskkill_tree", return_value=False):
            Sco._signal(proc)
        proc.kill.assert_called_once_with()

    def test_kill_all_uses_taskkill_on_windows(self):
        s = Sco()
        procs = [FakeProc(pid=11), FakeProc(pid=12)]
        s._procs.update(procs)
        with mock.patch.object(sco_mod, "_WINDOWS", True), \
                mock.patch.object(sco_mod, "taskkill_tree", return_value=True) as tk:
            self.assertEqual(s.kill_all(), 2)
        self.assertEqual(sorted(c[0][0] for c in tk.call_args_list), [11, 12])

    def test_taskkill_comes_from_the_system_folder(self):
        root = "C:\\Windows"
        expected = "C:\\Windows\\System32\\taskkill.exe"
        with mock.patch.object(sco_mod.os.path, "isfile", side_effect=lambda p: p == expected):
            self.assertEqual(sco_mod._system_tool("taskkill.exe", {"SystemRoot": root}), expected)
            self.assertEqual(sco_mod._system_tool("taskkill.exe", {"SYSTEMROOT": root}), expected)
            self.assertEqual(sco_mod._system_tool("taskkill.exe", {}), "taskkill.exe")
        with mock.patch.object(sco_mod.os.path, "isfile", return_value=False):
            self.assertEqual(sco_mod._system_tool("taskkill.exe", {"SystemRoot": root}), "taskkill.exe")


class PaginationTests(unittest.TestCase):
    def test_no_jobs_found(self):
        self.assertEqual(parse_jobs_output(fixture_text("no_jobs.txt")), [])
        s = ScriptedSco(lambda a: (0, fixture_text("no_jobs.txt"), ""))
        self.assertEqual(s.list_jobs("demo-ws"), [])
        self.assertEqual(len(s.calls), 1)

    def test_fixture_list_parses(self):
        jobs = parse_jobs_output(fixture_text("jobs_list.json"))
        self.assertEqual(len(jobs), 23)

    def test_pages_until_short_page(self):
        s = ScriptedSco(paged_responder(fake_jobs(450)))
        jobs = s.list_jobs("demo-ws", page_size=200)
        self.assertEqual(len(jobs), 450)
        self.assertEqual([_opt(c, "page-token") for c in s.calls], ["1", "2", "3"])

    def test_dedupe_and_stop_when_backend_repeats(self):
        page = fake_jobs(200)
        s = ScriptedSco(lambda a: (0, json.dumps(page), ""))
        jobs = s.list_jobs("demo-ws", page_size=200)
        self.assertEqual(len(jobs), 200)
        self.assertEqual(len({j["name"] for j in jobs}), 200)
        self.assertEqual(len(s.calls), 2)

    def test_max_pages(self):
        s = ScriptedSco(paged_responder(fake_jobs(10000)))
        jobs = s.list_jobs("demo-ws", page_size=25, max_pages=3)
        self.assertEqual(len(jobs), 75)
        self.assertEqual(len(s.calls), 3)

    def test_page_size_halving_keeps_offset(self):
        jobs = fake_jobs(450)
        s = ScriptedSco(paged_responder(jobs, too_large_if=lambda size, page: size == 200 and page == 2))
        got = s.list_jobs("demo-ws", page_size=200)
        self.assertEqual([j["name"] for j in got], [j["name"] for j in jobs])
        sizes = [(_opt(c, "page-size"), _opt(c, "page-token")) for c in s.calls]
        self.assertEqual(sizes, [("200", "1"), ("200", "2"), ("100", "3"), ("100", "4"), ("100", "5")])

    def test_halving_floor_then_error(self):
        s = ScriptedSco(paged_responder(fake_jobs(10), too_large_if=lambda size, page: True))
        with self.assertRaises(ScoError) as ctx:
            s.list_jobs("demo-ws", page_size=200)
        self.assertEqual(ctx.exception.kind, "too_large")
        self.assertEqual([_opt(c, "page-size") for c in s.calls], ["200", "100", "50", "25"])

    def test_default_page_size_shrinks_after_halving(self):
        s = ScriptedSco(paged_responder(fake_jobs(30), too_large_if=lambda size, page: size > 100))
        s.list_jobs("demo-ws")
        self.assertEqual(s.page_size, 100)

    def test_list_arguments(self):
        s = ScriptedSco(lambda a: (0, "No jobs found\n", ""))
        s.list_active_jobs("demo-ws")
        s.list_jobs("demo-ws", created_after=1796675400.0, user_name="L900000001")
        active, recent = s.calls
        self.assertIn("--filter", active)
        self.assertEqual(active[active.index("--filter") + 1], ACTIVE_FILTER)
        self.assertIn('state="RUNNING" OR state="STARTING"', ACTIVE_FILTER)
        self.assertIn("--created-after=2026-12-07T20:30:00Z", recent)
        self.assertIn("--user-name=L900000001", recent)
        self.assertIn("--format", recent)

    def test_on_page_without_keeping(self):
        pages = []
        s = ScriptedSco(paged_responder(fake_jobs(60)))
        out = s.list_jobs("demo-ws", page_size=25, on_page=lambda n, items: pages.append((n, len(items))),
                          keep=False)
        self.assertEqual(out, [])
        self.assertEqual(pages, [(1, 25), (2, 25), (3, 10)])


class CciParserTests(unittest.TestCase):
    def setUp(self):
        self.apps = parse_cci(fixture_text("cci.txt"), me="L900000001")

    def test_count_and_first(self):
        self.assertEqual(len(self.apps), 20)
        a = self.apps[0]
        self.assertEqual(a["display_name"], "app-3b9a")
        self.assertEqual(a["name"], "app-3b9a7312")
        self.assertEqual(a["cluster"], "debug-cluster-a")
        self.assertEqual(a["cluster_display"], "debug_cluster_a")
        self.assertEqual((a["ready"], a["total"]), (0, 1))
        self.assertEqual(a["spec"], "0XN6lS-80GB")
        self.assertEqual((a["gpus"], a["vcpu"], a["mem_gib"]), (0, 2, 8))
        self.assertEqual(a["user"], "L900000001")
        self.assertTrue(a["mine"])
        self.assertEqual(a["created"], 1796663709.0)  # 2026-12-07 17:15:09 UTC
        self.assertEqual(a["state"], "SUSPENDED")
        self.assertEqual(a["priority"], "NORMAL")

    def test_mig_and_states(self):
        mig = next(a for a in self.apps if a["name"] == "app-195cb8ff")
        self.assertEqual(mig["spec"], "1Xn6lv-3g-40g-40GB")
        self.assertEqual((mig["gpus"], mig["vcpu"], mig["mem_gib"]), (1, 8, 128))
        self.assertEqual(mig["state"], "PROGRESSING")
        self.assertFalse(mig["mine"])
        running = [a for a in self.apps if a["state"] == "RUNNING"]
        self.assertEqual(len(running), 2)
        self.assertTrue(all(a["ready"] == 1 for a in running))

    def test_short_last_fragment_time(self):
        a = next(a for a in self.apps if a["name"] == "app-7d1826ec")
        self.assertEqual(a["created"], 1796623201.0)  # 2026-12-07 06:00:01 UTC
        b = next(a for a in self.apps if a["name"] == "app-7381002c")
        self.assertEqual((b["vcpu"], b["mem_gib"]), (22, 230))

    def test_empty_table(self):
        empty = ("+--------------+----------------------+----------------+---------------+------+---------+"
                 "-------------+-------+----------+\n"
                 "| Display Name | Cluster Display Name | Instance Count | Instance Spec | Zone | Creator |"
                 " Create Time | State | Priority |\n"
                 "|    (Name)    |    (Cluster Name)    | (Ready/Total)  |               |      |         |"
                 "             |       |          |\n"
                 "+--------------+----------------------+----------------+---------------+------+---------+"
                 "-------------+-------+----------+\n"
                 "+--------------+----------------------+----------------+---------------+------+---------+"
                 "-------------+-------+----------+\n")
        self.assertEqual(parse_cci(empty), [])
        self.assertEqual(parse_cci("No apps found\n"), [])
        self.assertEqual(parse_cci(""), [])

    def test_unrecognized_output_is_an_error(self):
        with self.assertRaises(ScoError):
            parse_cci("something unexpected\n")

    def test_long_wrapped_display_name_and_three_line_cells(self):
        def chunks(text, w):
            return [text[i:i + w] for i in range(0, len(text), w)]

        widths = [8, 8, 5, 8, 3, 10, 8, 9, 8]
        header = ["Display Name", "Cluster Display Name", "Instance Count", "Instance Spec", "Zone",
                  "Creator", "Create Time", "State", "Priority"]
        records = [
            [chunks("notebook-for-long-run", 8) + chunks("(app-12345678)", 8),
             chunks("debug_cluster_a", 8) + chunks("(debug-cluster-a)", 8),
             ["1/1"], chunks("1XN6lS-80GB(GPU:1, vCPU:8, Memory:128GiB)", 8), ["z1"],
             ["L900000001"], chunks("2026-12-07 17:15:09.848918 +0000 GMT", 8), ["RUNNING"], ["NORMAL"]],
            [["short", "(app-2)"], ["gpu_a", "(gpu-a)"], ["0/1"],
             chunks("0XN6lS(GPU:0, vCPU:2, Memory:8GiB)", 8), ["z1"], ["L900000002"],
             chunks("2026-12-06 01:02:03.0 +0000 GMT", 8), ["SUSPENDED"], ["NORMAL"]],
        ]
        border = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
        lines = [border, "|" + "|".join(" %s " % h for h in header) + "|", border]
        for rec in records:
            for i in range(max(len(c) for c in rec)):
                lines.append("|" + "|".join(" %s " % (rec[k][i] if i < len(rec[k]) else "").ljust(w)
                                            for k, w in enumerate(widths)) + "|")
        lines.append(border)
        self.assertGreaterEqual(len(records[0][0]), 3)  # the display cell wraps over 3+ lines
        apps = parse_cci("\n".join(lines), me="L900000001")
        self.assertEqual(len(apps), 2)
        a, b = apps
        self.assertEqual(a["display_name"], "notebook-for-long-run")
        self.assertEqual(a["name"], "app-12345678")
        self.assertEqual(a["cluster_display"], "debug_cluster_a")
        self.assertEqual(a["cluster"], "debug-cluster-a")
        self.assertEqual((a["gpus"], a["vcpu"], a["mem_gib"]), (1, 8, 128))
        self.assertEqual(a["spec"], "1XN6lS-80GB")
        self.assertEqual(a["user"], "L900000001")
        self.assertTrue(a["mine"])
        self.assertEqual(a["created"], 1796663709.0)
        self.assertEqual(a["state"], "RUNNING")
        self.assertEqual(b["name"], "app-2")
        self.assertEqual(b["display_name"], "short")
        self.assertFalse(b["mine"])
        self.assertEqual(b["state"], "SUSPENDED")
        self.assertEqual((b["gpus"], b["vcpu"], b["mem_gib"]), (0, 2, 8))
        self.assertEqual(b["created"], 1796518923.0)  # 2026-12-06 01:02:03 UTC


class TableTimeTests(unittest.TestCase):
    def test_offsets(self):
        utc = 1796663709.0  # 2026-12-07 17:15:09 UTC
        self.assertEqual(parse_table_time("2026-12-07 17:15:09.848918 +0000 GMT"), utc)
        self.assertEqual(parse_table_time("2026-12-07 17:15:09.848918 +0000 UTC"), utc)
        self.assertEqual(parse_table_time("2026-12-08 01:15:09.848918 +0800 CST"), utc)
        self.assertEqual(parse_table_time("2026-12-07 12:15:09 -0500 EST"), utc)
        self.assertEqual(parse_table_time("2026-12-07 22:45:09.1 +0530 IST"), utc)
        self.assertEqual(parse_table_time("2026-12-07 18:15:09 +01:00"), utc)
        self.assertEqual(parse_table_time("2026-12-07 17:15:09"), utc)  # no offset: UTC
        # Hard-wrapped cells are joined without separators; a wrap may also eat a space.
        self.assertEqual(parse_table_time("".join(["2026-12-08 0", "1:15:09.8489", "18 +0800 CST"])), utc)
        self.assertEqual(parse_table_time("2026-12-0801:15:09.848918+0800 CST"), utc)
        self.assertIsNone(parse_table_time("not a time"))
        self.assertIsNone(parse_table_time(""))

    def test_windows_local_time(self):
        # Go ignores TZ on Windows, so sco there prints the computer's own zone and offset.
        utc = 1796663709.0  # 2026-12-07 17:15:09 UTC
        self.assertEqual(parse_table_time("2026-12-08 01:15:09.848918 +0800 CST"), utc)
        self.assertEqual(parse_table_time("2026-12-07 12:15:09.848918 -0500 EST"), utc)
        lines = fixture_text("cci.txt").splitlines()
        swap = {"7:15:09.8489": "2:15:09.8489", "18 +0000 GMT": "18 -0500 EST"}
        for i in (4, 5, 6):
            for old, new in swap.items():
                lines[i] = lines[i].replace(old, new)
        apps = parse_cci("\n".join(lines), me="L900000001")
        self.assertEqual(apps[0]["created"], utc)

    def test_cci_table_in_china_time(self):
        # The same table as the fixture, printed by sco on a Mac set to China Standard Time.
        lines = fixture_text("cci.txt").splitlines()
        swap = {"2026-12-07 1": "2026-12-08 0", "7:15:09.8489": "1:15:09.8489", "18 +0000 GMT": "18 +0800 CST"}
        for i in (4, 5, 6):
            for old, new in swap.items():
                lines[i] = lines[i].replace(old, new)
        apps = parse_cci("\n".join(lines), me="L900000001")
        self.assertEqual(apps[0]["name"], "app-3b9a7312")
        self.assertEqual(apps[0]["created"], 1796663709.0)  # 2026-12-07 17:15:09 UTC
        self.assertEqual(apps[1:], parse_cci(fixture_text("cci.txt"), me="L900000001")[1:])


class WorkerParserTests(unittest.TestCase):
    def test_fixture(self):
        workers = parse_workers(fixture_text("workers.txt"))
        self.assertEqual(len(workers), 2)
        w0, w1 = workers
        self.assertEqual(w0["name"], "pt-f6fd9889d808796613641a8e37ec794c-worker-0")
        self.assertEqual(w0["resource"], "N6lS(加速芯片:1, vCPU:22核, 内存:230GiB)")
        self.assertEqual(w0["host_ip"], "10.0.12.34")
        self.assertEqual(w0["pod_ip"], "10.0.56.78")
        self.assertEqual(w0["phase"], "Running")
        self.assertEqual((w1["host_ip"], w1["pod_ip"], w1["phase"]), ("", "", "Pending"))

    def test_empty(self):
        table = ("+-------------+----------+---------+--------+-------+\n"
                 "| WORKER_NAME | RESOURCE | HOST_IP | POD_IP | PHASE |\n"
                 "+-------------+----------+---------+--------+-------+\n"
                 "+-------------+----------+---------+--------+-------+\n")
        self.assertEqual(parse_workers(table), [])


class AfsParserTests(unittest.TestCase):
    def test_fixture(self):
        rows = parse_afs(fixture_text("afs.txt"))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["id"], "11111111-2222-4333-8444-555555555555")
        self.assertEqual(r["dir"], "/L900000001")
        self.assertEqual(r["used_text"], "1.6 TB")
        self.assertEqual(r["quota_text"], "2.2 TB")
        self.assertEqual(r["used_bytes"], int(1.6 * 1024 ** 4))
        self.assertEqual(r["quota_bytes"], int(2.2 * 1024 ** 4))
        self.assertEqual(r["used_files"], 3579443)
        self.assertIsNone(r["files_quota"])
        self.assertEqual(r["state"], "setting")

    def test_header_only_and_empty(self):
        header = fixture_text("afs.txt").splitlines()[0] + "\n"
        self.assertEqual(parse_afs(header), [])
        self.assertEqual(parse_afs(""), [])

    def test_values_with_spaces_in_every_column(self):
        text = ("  ID      DIR PATH   FILE QUANTITY QUOTA  USED FILE QUANTITY  CAPACITY QUOTA  "
                "USED CAPACITY  RUNNING STATE\n"
                "  abc-1   /team/a b  1000                 12                  500 GB          "
                "12.5 MB        ok\n")
        r = parse_afs(text)[0]
        self.assertEqual(r["dir"], "/team/a b")
        self.assertEqual(r["files_quota"], 1000)
        self.assertEqual(r["quota_bytes"], 500 * 1024 ** 3)
        self.assertEqual(r["used_bytes"], int(12.5 * 1024 ** 2))

    def test_parse_size(self):
        self.assertEqual(parse_size("0"), 0)
        self.assertEqual(parse_size("1 KB"), 1024)
        self.assertEqual(parse_size("1.5GiB"), int(1.5 * 1024 ** 3))
        self.assertEqual(parse_size("2 PB"), 2 * 1024 ** 5)
        self.assertEqual(parse_size("12 B"), 12)
        self.assertIsNone(parse_size("-"))
        self.assertIsNone(parse_size(None))


if __name__ == "__main__":
    unittest.main()
