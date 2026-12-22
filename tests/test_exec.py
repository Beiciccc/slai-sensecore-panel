"""The one exec channel: allowlist, argument checks and the pseudo-terminal runner."""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from scpanel import sco as sco_mod
from scpanel.gpu import parse_smi
from scpanel.sco import (EXEC_COMMAND, GPU_QUERY_SCRIPT, MARK_APPS, MARK_BEGIN, MARK_END, MARK_GPU, Sco, ScoError,
                         check_command, check_exec_command)

WORKER = "pt-0123456789abcdef0123456789abcdef-worker-0"


class TtyRecorder(Sco):
    """Sco whose terminal session is answered by a function; records what would have run."""

    def __init__(self, text="", **kw):
        Sco.__init__(self, path="/nonexistent/sco", **kw)
        self.text = text
        self.calls = []

    def _exec(self, args, timeout):
        self.calls.append(("exec", list(args)))
        return 0, "", ""

    def _exec_tty(self, args, script, timeout):
        self.calls.append(("tty", list(args), script, timeout))
        return self.text


class AllowlistTests(unittest.TestCase):
    def test_exec_is_refused_by_every_general_entry(self):
        variants = [
            ["acp", "jobs", "exec", "pt-abc"],
            ["acp", "jobs", "exec", "--workspace-name=demo-ws", "--worker-name=%s" % WORKER, "pt-abc"],
            ["acp", "jobs", "exec", "pt-abc", "--", "nvidia-smi"],
        ]
        for args in variants:
            with self.assertRaises(ScoError) as ctx:
                check_command(args)
            self.assertEqual(ctx.exception.kind, "forbidden_command")
            s = TtyRecorder()
            with mock.patch("subprocess.Popen") as popen:
                with self.assertRaises(ScoError):
                    s.run(args)
                with self.assertRaises(ScoError):
                    s._run_both(args)
                popen.assert_not_called()
            self.assertEqual(s.calls, [])
        self.assertNotIn(EXEC_COMMAND, sco_mod.ALLOWED_COMMANDS)

    def test_exec_shape(self):
        good = ["acp", "jobs", "exec", "--workspace-name=demo-ws", "--worker-name=%s" % WORKER, "pt-abc12345"]
        check_exec_command(good)
        check_exec_command(good + ["--profile=dev"])
        bad = [
            good[:5],
            good + ["--profile=dev", "extra"],
            good + ["nvidia-smi"],
            good + ["--debug"],
            good + ["--profile=--debug"],
            good + ["--profile=-x"],
            ["acp", "jobs", "list"] + good[3:],
            good[:3] + ["--worker-name=%s" % WORKER, "--workspace-name=demo-ws", "pt-abc12345"],
            good[:3] + ["--workspace-name=demo ws"] + good[4:],
            good[:3] + ["--workspace-name="] + good[4:],
            good[:4] + ["--worker-name=-x"] + good[5:],
            good[:4] + ["--worker-name=Bad_Name"] + good[5:],
            good[:4] + ["--worker-name=a;rm -rf x"] + good[5:],
            good[:4] + ["--worker-name=" + "a" * 200] + good[5:],
            good[:4] + ["--worker-name=pt-x-"] + good[5:],
            good[:5] + ["--debug"],
            good[:5] + ["Pt-Bad"],
            # A trailing newline must not slip through: the patterns match the whole value.
            good[:3] + ["--workspace-name=demo-ws\n"] + good[4:],
            good[:4] + ["--worker-name=%s\n" % WORKER] + good[5:],
            good[:5] + ["pt-abc12345\n"],
            good + ["--profile=dev\n"],
            "acp jobs exec",
            None,
        ]
        for args in bad:
            with self.assertRaises(ScoError, msg=args) as ctx:
                check_exec_command(args)
            self.assertEqual(ctx.exception.kind, "forbidden_command")

    def test_gpu_query_checks_names_before_anything_runs(self):
        s = TtyRecorder()
        for ws, name, worker, kind in (
                ("demo-ws", "--debug", WORKER, "not_found"),
                ("demo-ws", "pt-abc;ls", WORKER, "not_found"),
                ("demo-ws", "pt-abc", "--worker-name=x", "not_found"),
                ("demo-ws", "pt-abc", "worker 0", "not_found"),
                ("demo-ws", "pt-abc", "", "not_found"),
                ("demo-ws", "pt-abc\n", WORKER, "not_found"),
                ("demo-ws", "pt-abc", WORKER + "\n", "not_found"),
                ("demo-ws\n", "pt-abc", WORKER, "forbidden_command"),
                ("demo ws", "pt-abc", WORKER, "forbidden_command"),
                ("", "pt-abc", WORKER, "forbidden_command")):
            with self.assertRaises(ScoError) as ctx:
                s.gpu_query(ws, name, worker)
            self.assertEqual(ctx.exception.kind, kind, (ws, name, worker))
        for profile in ("bad profile", "dev\n"):
            s.profile = profile
            with self.assertRaises(ScoError) as ctx:
                s.gpu_query("demo-ws", "pt-abc", WORKER)
            self.assertEqual(ctx.exception.kind, "forbidden_command")
        self.assertEqual(s.calls, [])
        for name in ("pt-abc\n", "--debug"):
            with self.assertRaises(ScoError):
                s.describe_job("demo-ws", name)
            with self.assertRaises(ScoError):
                s.get_workers("demo-ws", name)
        self.assertEqual(s.calls, [])

    @unittest.skipUnless(sco_mod.tty_supported(), "needs a pseudo-terminal")
    def test_gpu_query_sends_only_the_constant_line(self):
        text = "\r\n".join([MARK_BEGIN, MARK_GPU, "0, NVIDIA H100 80GB HBM3, GPU-0, 5, 1, 10, 100, 30, 70, 700",
                            MARK_APPS, MARK_END])
        s = TtyRecorder(text, profile="dev")
        out = s.gpu_query("demo-ws", "pt-abc12345", WORKER, timeout=12)
        self.assertEqual(parse_smi(out)["gpus"][0]["util"], 5.0)
        kind, args, script, timeout = s.calls[0]
        self.assertEqual(kind, "tty")
        self.assertEqual(args, ["acp", "jobs", "exec", "--workspace-name=demo-ws", "--worker-name=%s" % WORKER,
                                "pt-abc12345", "--profile=dev"])
        self.assertIs(script, GPU_QUERY_SCRIPT)
        self.assertEqual(timeout, 12)

    @unittest.skipUnless(sco_mod.tty_supported(), "needs a pseudo-terminal")
    def test_failure_kinds_without_markers(self):
        cases = [
            ('{"level":"error","message":"Error: failed to exec: 401 Unauthorized"}\r\n', "auth"),
            ('{"level":"error","message":"Error: failed to exec: 404 Not Found"}\r\n', "not_found"),
            ('{"level":"error","message":"Error: something broke"}\r\n', "login"),
            ("Error: container is not running\r\n", "login"),
            ("", "login"),
            ("$ " + GPU_QUERY_SCRIPT + "\r\n" + MARK_BEGIN + "\r\n" + MARK_GPU + "\r\n", "parse"),
        ]
        for text, kind in cases:
            with self.assertRaises(ScoError, msg=text) as ctx:
                TtyRecorder(text).gpu_query("demo-ws", "pt-abc12345", WORKER)
            self.assertEqual(ctx.exception.kind, kind, text)


# A stand-in for sco: refuses to run without a terminal (like the real exec), prints a
# login banner, then acts as the container shell. FAKE_MODE picks a scenario; in "shell"
# mode a real shell ($FAKE_SHELL, started after $FAKE_DELAY seconds) answers the typed line.
_FAKE_SCO = r"""#!/bin/sh
echo "$$" > "$FAKE_DIR/pid"
printf '%s\n' "$@" > "$FAKE_DIR/args"
if [ ! -t 0 ]; then
  echo '{"level":"error","message":"Error: the input device is not a TTY"}' >&2
  exit 1
fi
case "$FAKE_MODE" in
  denied)
    echo '{"level":"error","message":"Error: failed to exec: 403 Forbidden"}'
    exit 1 ;;
  shell)
    echo "Connecting..."
    if [ -n "$FAKE_DELAY" ]; then /bin/sleep "$FAKE_DELAY"; fi
    exec $FAKE_SHELL ;;
  hang)
    trap 'echo int >> "$FAKE_DIR/received"' INT ;;
esac
echo "Connecting..."
while IFS= read -r line; do
  case "$line" in
    exit) echo exit >> "$FAKE_DIR/received"; echo "exit"; exit 0 ;;
    *nvidia-smi*)
      printf '%s\n' "$line" > "$FAKE_DIR/typed"
      echo "__SCPANEL_BEGIN__"
      echo "__SCPANEL_GPU__"
      echo "0, NVIDIA H100 80GB HBM3, GPU-00000000-1111-2222-3333-444444444444, 63, 20, 65134, 81559, 50, 471.41, 700.00"
      if [ "$FAKE_MODE" = "hang" ]; then /bin/sleep 30; fi
      echo "__SCPANEL_APPS__"
      echo "GPU-00000000-1111-2222-3333-444444444444, 799, 21598"
      echo "__SCPANEL_END__" ;;
  esac
done
"""

# The container's nvidia-smi for "shell" mode, and a `sleep` that returns at once so the
# reading loop of containers without `timeout` does not slow the tests down.
_FAKE_SMI = r"""#!/bin/sh
case "$1" in
  --query-gpu=*)
    echo "0, NVIDIA H100 80GB HBM3, GPU-00000000-1111-2222-3333-444444444444, 41, 20, 65134, 81559, 50, 471.41, 700.00" ;;
  --query-compute-apps=*)
    echo "GPU-00000000-1111-2222-3333-444444444444, 799, 21598" ;;
esac
"""


@unittest.skipUnless(sco_mod.tty_supported() and os.path.exists("/bin/sh"), "needs a pseudo-terminal")
class PtyTests(unittest.TestCase):
    """The real pseudo-terminal runner against a shell script standing in for sco."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.exe = os.path.join(self.dir, "sco")
        with open(self.exe, "w", encoding="utf-8") as f:
            f.write(_FAKE_SCO)
        os.chmod(self.exe, 0o755)
        self.bin = os.path.join(self.dir, "bin")
        self.home = os.path.join(self.dir, "home")
        os.mkdir(self.bin)
        os.mkdir(self.home)
        for name, body in (("nvidia-smi", _FAKE_SMI), ("sleep", "#!/bin/sh\nexit 0\n")):
            path = os.path.join(self.bin, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            os.chmod(path, 0o755)
        self.sco = Sco(path=self.exe)
        self.sco.login_wait = 0.4

    def env(self, mode="", shell="", delay=""):
        # A container-like environment for "shell" mode: its own HOME and PATH, no rc files.
        # HISTFILE is set too, so a HISTFILE exported by whoever runs the tests is not used.
        return {"FAKE_DIR": self.dir, "FAKE_MODE": mode, "FAKE_SHELL": shell, "FAKE_DELAY": delay,
                "HOME": self.home, "PATH": self.bin + os.pathsep + "/usr/bin:/bin", "ENV": "",
                "HISTCONTROL": "", "HISTFILE": os.path.join(self.home, ".bash_history"),
                "BASH_SILENCE_DEPRECATION_WARNING": "1"}

    def run_query(self, mode="", timeout=20, **kw):
        with mock.patch.dict(os.environ, self.env(mode, **kw)):
            return self.sco.gpu_query("demo-ws", "pt-abc12345", WORKER, timeout=timeout)

    def raw_session(self, lines, mode="shell", shell="/bin/sh -i", wait=15):
        """Start the stand-in on a terminal, type ``lines`` and read until it ends by itself.

        Returns (everything printed, whether the process ended)."""
        with mock.patch.dict(os.environ, self.env(mode, shell)):
            env = dict(os.environ, TERM="dumb")
        child = sco_mod._TtyChild([self.exe], env, threading.Lock(), set())
        out = bytearray()
        try:
            time.sleep(0.3)
            for line in lines:
                child.write(line.encode("utf-8") + b"\n")
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline:
                chunk = child.read(0.2)
                if chunk:
                    out.extend(chunk)
                elif chunk == b"" or child.poll():
                    break
            # The end of the output can come a moment before the process can be reaped.
            reap_by = time.monotonic() + 2
            while not child.poll() and time.monotonic() < reap_by:
                time.sleep(0.01)
            ended = child.poll()
        finally:
            child.close()
        return bytes(out).decode("utf-8", "replace"), ended

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def pid_alive(self):
        pid = int(self.read("pid").strip())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def test_reads_the_marked_output_from_a_terminal(self):
        out = parse_smi(self.run_query())
        self.assertEqual(out["gpus"][0]["util"], 63.0)
        self.assertEqual(out["gpus"][0]["procs"], 1)
        self.assertEqual(self.read("args").split("\n")[:6],
                         ["acp", "jobs", "exec", "--workspace-name=demo-ws", "--worker-name=%s" % WORKER,
                          "pt-abc12345"])
        self.assertEqual(self.read("typed").rstrip("\n"), GPU_QUERY_SCRIPT)
        self.assertFalse(self.pid_alive())
        self.assertEqual(self.sco._tty_pids, set())

    def test_login_failure_is_classified(self):
        with self.assertRaises(ScoError) as ctx:
            self.run_query("denied")
        self.assertEqual(ctx.exception.kind, "auth")
        self.assertIn("403", ctx.exception.message)

    def test_timeout_ends_the_session(self):
        t0 = time.monotonic()
        # The stand-in gets longer to answer than the panel gives a container: this is about
        # what is typed, and a busy machine takes its time to run a signal handler.
        with mock.patch.object(sco_mod._converse, "__defaults__", (sco_mod.EXEC_EXIT_WAIT, 4)):
            with self.assertRaises(ScoError) as ctx:
                self.run_query("hang", timeout=2)
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertLess(time.monotonic() - t0, 10)
        deadline = time.monotonic() + 3
        while self.pid_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(self.pid_alive())
        # Before giving up, Ctrl-C and "exit" were typed (in case they reach the container shell).
        self.assertEqual(self.read("received").split(), ["int", "exit"])

    def test_kill_all_stops_a_running_session(self):
        errors = []

        def run():
            try:
                self.run_query("hang", timeout=25)
            except ScoError as e:
                errors.append(e.kind)

        t = threading.Thread(target=run)
        t.start()
        deadline = time.monotonic() + 5
        while not os.path.exists(os.path.join(self.dir, "typed")) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.sco.kill_all()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertFalse(self.pid_alive())
        with self.assertRaises(ScoError):
            self.run_query()  # closed: no new sessions

    def test_missing_executable(self):
        self.sco.path = os.path.join(self.dir, "missing", "sco")
        with mock.patch.object(sco_mod, "find_executable", lambda configured="": None):
            with self.assertRaises(ScoError) as ctx:
                self.run_query()
        self.assertEqual(ctx.exception.kind, "not_installed")

    @unittest.skipUnless(os.path.exists("/bin/bash"), "needs bash")
    def test_query_leaves_no_shell_history(self):
        history = os.path.join(self.home, ".bash_history")
        # Control: an interactive bash in this setup does write its history on exit.
        text, ended = self.raw_session(["true", "exit"], shell="/bin/bash --norc -i")
        self.assertTrue(ended, text)
        self.assertTrue(os.path.exists(history), text)
        os.remove(history)
        for _ in range(2):
            out = parse_smi(self.run_query("shell", shell="/bin/bash --norc -i"))
            self.assertEqual(out["gpus"][0]["util"], 41.0)
        self.assertFalse(os.path.exists(history))

    @unittest.skipUnless(os.path.exists("/bin/dash"), "needs dash")
    def test_slow_login_into_a_shell_without_line_editing(self):
        # The line is typed before the shell is up; dash then prints its prompt right in front
        # of the first output line. The blank line the query prints first keeps the begin
        # marker on a line of its own.
        out = parse_smi(self.run_query("shell", shell="/bin/dash -i", delay="1.2"))
        self.assertEqual(out["gpus"][0]["util"], 41.0)
        self.assertEqual(out["gpus"][0]["procs"], 1)

    def test_shells_answer_the_query(self):
        for shell in ("/bin/sh -i", "/bin/bash --norc -i", "/bin/zsh -f -i", "/bin/dash -i"):
            if not os.path.exists(shell.split()[0]):
                continue
            out = parse_smi(self.run_query("shell", shell=shell))
            self.assertEqual(out["gpus"][0]["util"], 41.0, shell)
            self.assertEqual(out["gpus"][0]["procs"], 1, shell)

    def test_shell_ends_by_itself_after_the_end_marker(self):
        # Nothing but the query line is typed: the shell must leave on its own.
        text, ended = self.raw_session([GPU_QUERY_SCRIPT])
        self.assertTrue(ended, text)
        self.assertIsNotNone(sco_mod.marked_section(text), text)


@unittest.skipIf(sco_mod.tty_supported(), "only where there is no pseudo-terminal")
class NoPtyTests(unittest.TestCase):
    def test_unsupported_without_starting_anything(self):
        s = Sco(path=sys.executable)
        with mock.patch("subprocess.Popen") as popen:
            with self.assertRaises(ScoError) as ctx:
                s.gpu_query("demo-ws", "pt-abc12345", WORKER)
            popen.assert_not_called()
        self.assertEqual(ctx.exception.kind, "unsupported")


if __name__ == "__main__":
    unittest.main()
