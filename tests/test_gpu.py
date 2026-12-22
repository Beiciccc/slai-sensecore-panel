"""GPU sampling: the nvidia-smi parser, the constant query script and the round scheduler."""

import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from _util import NOW

from scpanel import analytics, gpu, sco as sco_mod
from scpanel.analytics import Standing
from scpanel.config import ConfigStore
from scpanel.gpu import GpuSampler, parse_smi
from scpanel.sco import (GPU_QUERY_SCRIPT, MARK_APPS, MARK_BEGIN, MARK_END, MARK_GPU, MARK_NO_SMI, Sco,
                         ScoError, marked_section)
from scpanel.store import Store

ME = "L900000001"
REAL_TTY_SUPPORTED = sco_mod.tty_supported
UUID0 = "GPU-00000000-1111-2222-3333-444444444444"
UUID1 = "GPU-00000000-1111-2222-3333-555555555555"


def section(gpu_rows, app_rows=(), extra=()):
    return "\n".join([MARK_GPU] + list(extra) + list(gpu_rows) + [MARK_APPS] + list(app_rows))


def row(index, uuid, util, mem_util="10", used="65134", total="81559", temp="50", power="471.41",
        limit="700.00", name="NVIDIA H100 80GB HBM3"):
    return ", ".join([str(index), name, uuid, util, mem_util, used, total, temp, power, limit])


class ParserTests(unittest.TestCase):
    def test_single_gpu_from_the_measured_sample(self):
        text = section([row(0, UUID0, "0", "0")],
                       ["%s, 799, 21598" % UUID0, "%s, 523510, 24228" % UUID0, "%s, 524032, 19286" % UUID0])
        out = parse_smi(text)
        self.assertEqual(out["samples"], 1)
        g = out["gpus"][0]
        self.assertEqual(g["index"], 0)
        self.assertEqual(g["name"], "H100 80GB HBM3")
        self.assertEqual(g["util"], 0.0)
        self.assertEqual(g["mem_used_mib"], 65134)
        self.assertEqual(g["mem_total_mib"], 81559)
        self.assertEqual(g["mem_pct"], 79.9)
        self.assertEqual(g["temp_c"], 50)
        self.assertEqual(g["power_w"], 471.4)
        self.assertEqual(g["power_limit_w"], 700)
        self.assertEqual(g["procs"], 3)
        self.assertEqual(g["proc_mem_mib"], 65112)
        self.assertEqual([p["pid"] for p in out["procs"]], [799, 523510, 524032])
        self.assertNotIn("uuid", g)  # hardware ids are not kept

    def test_several_readings_are_averaged(self):
        rows = []
        for util0, util1 in (("0", "90"), ("80", "90"), ("40", "90")):
            rows.append(row(0, UUID0, util0, used="1000"))
            rows.append(row(1, UUID1, util1, used="2000", power="300"))
        rows[-2] = row(0, UUID0, "40", used="1500")  # the last reading of memory wins
        out = parse_smi(section(rows))
        self.assertEqual(out["samples"], 3)
        g0, g1 = out["gpus"]
        self.assertEqual((g0["index"], g1["index"]), (0, 1))
        self.assertEqual(g0["util"], 40.0)
        self.assertEqual(g0["readings"], 3)
        self.assertEqual(g0["mem_used_mib"], 1500)
        self.assertEqual(g1["util"], 90.0)
        self.assertEqual(g1["power_w"], 300.0)
        self.assertEqual((g0["procs"], g1["procs"]), (0, 0))  # no processes at all

    def test_missing_and_unsupported_fields(self):
        rows = [row(0, UUID0, "[N/A]", "[N/A]", temp="[N/A]", power="[Not Supported]", limit="[N/A]"),
                row(1, UUID1, "", "N/A", used="[N/A]", total="81559")]
        out = parse_smi(section(rows, ["%s, 77, [N/A]" % UUID0]))
        g0, g1 = out["gpus"]
        for k in ("util", "mem_util", "temp_c", "power_w", "power_limit_w"):
            self.assertIsNone(g0[k], k)
        self.assertEqual(g0["mem_pct"], 79.9)
        self.assertEqual(g0["procs"], 1)
        self.assertEqual(out["procs"], [{"gpu": 0, "pid": 77, "mem_mib": None}])
        self.assertIsNone(g1["util"])
        self.assertIsNone(g1["mem_pct"])
        self.assertFalse(gpu.is_low(g0))  # unknown utilisation is not "low"

    def test_fallback_output_without_timeout(self):
        # Containers without `timeout` take four readings in a loop; a stray shell message
        # inside the section is ignored.
        rows = ["sh: 1: timeout: not found"] + [row(0, UUID0, u) for u in ("10", "20", "30", "40")]
        out = parse_smi(section(rows))
        self.assertEqual(out["samples"], 4)
        self.assertEqual(out["gpus"][0]["util"], 25.0)

    def test_name_with_a_comma_and_unknown_process_gpu(self):
        out = parse_smi(section([row(3, UUID0, "50", name="Vendor GPU, Rev 2")],
                                ["GPU-ffffffff-0000-0000-0000-000000000000, 12, 100", "No running processes found"]))
        self.assertEqual(out["gpus"][0]["name"], "Vendor GPU, Rev 2")
        self.assertEqual(out["gpus"][0]["index"], 3)
        self.assertEqual(out["procs"], [{"gpu": None, "pid": 12, "mem_mib": 100.0}])

    def test_no_nvidia_smi(self):
        with self.assertRaises(ScoError) as ctx:
            parse_smi(MARK_NO_SMI)
        self.assertEqual(ctx.exception.kind, "no_nvidia_smi")

    def test_nvidia_smi_error_and_garbage(self):
        with self.assertRaises(ScoError) as ctx:
            parse_smi(section(["NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver."]))
        self.assertEqual(ctx.exception.kind, "smi_error")
        self.assertIn("NVIDIA-SMI has failed", ctx.exception.message)
        for text in ("", "random text\nmore", "0, x, y"):
            with self.assertRaises(ScoError) as ctx:
                parse_smi(text)
            self.assertEqual(ctx.exception.kind, "parse")

    def test_marked_section_ignores_the_echoed_command(self):
        terminal = ("Last login: today\r\n\x1b[?2004hroot@pod:/# " + GPU_QUERY_SCRIPT + "\r\n\x1b[?2004l\r"
                    + MARK_BEGIN + "\r\n" + MARK_GPU + "\r\n" + row(0, UUID0, "7") + "\r\n" + MARK_APPS
                    + "\r\n" + MARK_END + "\r\n\x1b]0;root@pod\x07root@pod:/# exit\r\n")
        sec = marked_section(terminal)
        self.assertIsNotNone(sec)
        self.assertNotIn("nvidia-smi --query", sec)
        self.assertEqual(parse_smi(sec)["gpus"][0]["util"], 7.0)
        # The typed line alone (markers split in two) is not a section.
        self.assertIsNone(marked_section("root@pod:/# " + GPU_QUERY_SCRIPT + "\r\n"))
        self.assertIsNone(marked_section(MARK_BEGIN + "\n" + MARK_GPU + "\n"))  # no end marker

    def test_marked_section_reads_the_framing_of_sco_exec(self):
        # As a real session prints it: bracketed paste off, "\r\r\n" line ends and a \x01
        # (sco's stream id) at the start of each chunk of output, marker lines included.
        rows = [row(0, UUID0, u) for u in ("99", "100", "98")]
        terminal = ("root@pod:/workspace# " + GPU_QUERY_SCRIPT + "\r\r\n\x1b[?2004l\r\x01\r\r\n"
                    + MARK_BEGIN + "\r\r\n\x01" + MARK_GPU + "\r\r\n"
                    + "".join("\x01" + r + "\r\r\n" for r in rows)
                    + "\x01" + MARK_APPS + "\r\r\n\x01" + UUID0 + ", 4242, 33044\r\r\n"
                    + UUID0 + ", 4243, 9784\r\r\n\x01" + MARK_END + "\r\r\nexit\r\r\nexit\r\n")
        sec = marked_section(terminal)
        self.assertIsNotNone(sec)
        self.assertNotIn("\x01", sec)
        out = parse_smi(sec)
        self.assertEqual(len(out["gpus"]), 1)
        self.assertEqual(out["gpus"][0]["util"], 99.0)
        self.assertEqual(len(out["procs"]), 2)


_FAKE_SMI = r'''#!/bin/sh
case "$1" in
  --query-gpu=*)
    n=1
    case "$*" in *-lms*) n=6 ;; esac
    i=0
    while [ $i -lt $n ]; do
      echo "0, NVIDIA H100 80GB HBM3, GPU-00000000-1111-2222-3333-444444444444, 60, 30, 1000, 81559, 40, 300.00, 700.00"
      echo "1, NVIDIA H100 80GB HBM3, GPU-00000000-1111-2222-3333-555555555555, 0, 0, 500, 81559, 30, 70.00, 700.00"
      i=$((i + 1))
    done
    echo "$*" >> "$LOG" ;;
  --query-compute-apps=*)
    echo "GPU-00000000-1111-2222-3333-444444444444, 42, 900"
    echo "$*" >> "$LOG" ;;
esac
'''

_FAKE_TIMEOUT = '''#!/bin/sh
echo "timeout $1" >> "$LOG"
shift
exec "$@"
'''


@unittest.skipUnless(os.name == "posix" and os.path.exists("/bin/sh"), "runs the query with /bin/sh")
class QueryScriptTests(unittest.TestCase):
    """The constant query line itself, run by /bin/sh against a stand-in nvidia-smi."""

    def run_script(self, with_smi=True, with_timeout=True):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        log = os.path.join(d, "calls.log")

        def put(name, body):
            path = os.path.join(d, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            os.chmod(path, 0o755)

        if with_smi:
            put("nvidia-smi", _FAKE_SMI)
        if with_timeout:
            put("timeout", _FAKE_TIMEOUT)
        put("sleep", "#!/bin/sh\necho \"sleep $1\" >> \"$LOG\"\n")
        out = subprocess.run(["/bin/sh", "-c", GPU_QUERY_SCRIPT], env={"PATH": d, "LOG": log},
                             capture_output=True, timeout=30)
        calls = ""
        if os.path.exists(log):
            with open(log, encoding="utf-8") as f:
                calls = f.read()
        return out.stdout.decode("utf-8"), calls

    def test_with_timeout(self):
        text, calls = self.run_script()
        out = parse_smi(marked_section(text))
        self.assertEqual(out["samples"], 6)
        self.assertEqual(len(out["gpus"]), 2)
        self.assertEqual(out["gpus"][0]["procs"], 1)
        self.assertIn("timeout %d" % sco_mod.GPU_SAMPLE_SECONDS, calls)
        self.assertIn("-lms %d" % sco_mod.GPU_SAMPLE_LOOP_MS, calls)
        self.assertNotIn("sleep", calls)
        # The process list is read under `timeout` too, so a stuck nvidia-smi cannot hold
        # back the end marker.
        lines = calls.splitlines()
        apps = [i for i, l in enumerate(lines) if l.startswith("--query-compute-apps=")]
        self.assertEqual(len(apps), 1)
        self.assertEqual(lines[apps[0] - 1], "timeout %d" % sco_mod.GPU_APPS_SECONDS)

    def test_without_timeout_falls_back_to_a_loop(self):
        text, calls = self.run_script(with_timeout=False)
        out = parse_smi(marked_section(text))
        self.assertEqual(out["samples"], sco_mod.GPU_FALLBACK_READINGS)
        self.assertEqual(calls.count("sleep 1"), sco_mod.GPU_FALLBACK_READINGS)
        self.assertNotIn("-lms", calls)
        self.assertNotIn("timeout", calls)
        self.assertEqual(out["gpus"][0]["procs"], 1)  # the process list is still read

    def test_without_nvidia_smi(self):
        text, _ = self.run_script(with_smi=False)
        with self.assertRaises(ScoError) as ctx:
            parse_smi(marked_section(text))
        self.assertEqual(ctx.exception.kind, "no_nvidia_smi")

    def test_script_is_short_and_takes_no_input(self):
        # Typed into a terminal line, so it stays well below the 1024-byte canonical limit.
        self.assertLess(len(GPU_QUERY_SCRIPT), 1000)
        self.assertNotIn("\n", GPU_QUERY_SCRIPT)
        for needle in ("{", "}", "demo-ws", ME, "worker", "%s"):
            self.assertNotIn(needle, GPU_QUERY_SCRIPT)
        # Kept out of the shell history (leading space, no HISTFILE), the begin marker on a
        # line of its own, and the shell leaves by itself at the end.
        self.assertTrue(GPU_QUERY_SCRIPT.startswith(" unset HISTFILE; echo; echo "))
        self.assertTrue(GPU_QUERY_SCRIPT.endswith("; exit"))

    def test_other_shells(self):
        # The line must work the same in the shells a container may have (zsh does not split
        # unquoted variables, so the optional `timeout` must not rely on that).
        for shell in ("/bin/bash", "/bin/zsh", "/bin/dash"):
            if not os.path.exists(shell):
                continue
            for with_timeout in (True, False):
                d = tempfile.mkdtemp()
                self.addCleanup(shutil.rmtree, d, True)
                for name, body in (("nvidia-smi", _FAKE_SMI), ("timeout", _FAKE_TIMEOUT),
                                   ("sleep", "#!/bin/sh\nexit 0\n")):
                    if name == "timeout" and not with_timeout:
                        continue
                    path = os.path.join(d, name)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(body)
                    os.chmod(path, 0o755)
                args = [shell, "-f", "-c", GPU_QUERY_SCRIPT] if shell.endswith("zsh") else [shell, "-c", GPU_QUERY_SCRIPT]
                out = subprocess.run(args, env={"PATH": d, "LOG": os.path.join(d, "log")},
                                     capture_output=True, timeout=30)
                parsed = parse_smi(marked_section(out.stdout.decode("utf-8")))
                self.assertEqual(parsed["gpus"][0]["procs"], 1, (shell, with_timeout))
                self.assertEqual(parsed["samples"], 6 if with_timeout else sco_mod.GPU_FALLBACK_READINGS,
                                 (shell, with_timeout))


# ------------------------------------------------------------------ sampler

class FleetSco(Sco):
    """Answers get-workers from a table and the GPU query with a function; counts calls."""

    def __init__(self):
        Sco.__init__(self, path="/nonexistent/sco")
        self.workers = {}          # job name -> [(worker, phase)] or [(worker, phase, resource)]
        self.workers_error = None  # job name -> error message for get-workers, or None
        self.answer = None         # (name, worker) -> terminal text, or raises
        self.exec_calls = []
        self.worker_calls = []
        self.delay = 0.0
        self.active = 0
        self.peak = 0
        self.beside = 0            # calls that began while another one was running
        self.list_delay = 0.0
        self.list_active = 0
        self.list_peak = 0
        self.list_beside = 0
        self.list_log = []         # ("start" | "end", job name), in order
        self._count_lock = threading.Lock()

    def _exec(self, args, timeout):
        if args[:3] == ["acp", "jobs", "get-workers"]:
            name = args[3]
            with self._count_lock:
                self.worker_calls.append(name)
                self.list_beside += self.list_active > 0
                self.list_active += 1
                self.list_peak = max(self.list_peak, self.list_active)
                self.list_log.append(("start", name))
            try:
                if self.list_delay:
                    time.sleep(self.list_delay)
            finally:
                with self._count_lock:
                    self.list_active -= 1
                    self.list_log.append(("end", name))
            err = self.workers_error(name) if self.workers_error else None
            if err:
                return 70, "", '{"level":"error","message":"%s"}' % err
            rows = self.workers.get(name, [])
            lines = ["+------+-----+----+----+-------+",
                     "| WORKER_NAME | RESOURCE | HOST_IP | POD_IP | PHASE |",
                     "+------+-----+----+----+-------+"]
            for r in rows:
                w, phase = r[0], r[1]
                resource = r[2] if len(r) > 2 else "N6lS(加速芯片:8)"
                lines.append("| %s | %s | 10.0.0.1 | 10.1.0.1 | %s |" % (w, resource, phase))
            lines.append("+------+-----+----+----+-------+")
            return 0, "\n".join(lines) + "\n", ""
        return 1, "", '{"level":"error","message":"unexpected"}'

    def _exec_tty(self, args, script, timeout):
        assert script == GPU_QUERY_SCRIPT
        name, worker = args[5], args[4].split("=", 1)[1]
        with self._count_lock:
            self.exec_calls.append((name, worker))
            self.beside += self.active > 0
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.answer is not None:
                return self.answer(name, worker)
            return terminal([row(i, "GPU-%s-%d" % (worker[-12:], i), "70", used="40000") for i in range(2)])
        finally:
            with self._count_lock:
                self.active -= 1


def terminal(gpu_rows, apps=()):
    return "\r\n".join(["$ " + GPU_QUERY_SCRIPT, MARK_BEGIN, MARK_GPU] + list(gpu_rows) + [MARK_APPS]
                       + list(apps) + [MARK_END, "$ exit"]) + "\r\n"


def running_job(name, uid, gpus=8, replicas=1, quota="SPOT", user=ME):
    return {"name": name, "uid": uid, "display_name": "exp-" + name[-4:], "user": user, "mine": user == ME,
            "cluster": "gpu-cluster-a", "cluster_display": "gpu_cluster_a", "quota": quota,
            "spec_desc": "8XN6lS-80GB", "gpus": gpus * replicas, "nodes": replicas,
            "node_gpus": [[gpus, replicas]], "phase": "running", "state": "RUNNING", "created": NOW - 7200,
            "started": NOW - 900}


def worker_of(uid, i):
    return "pt-%s-worker-%d" % (uid, i)


class SamplerTestCase(unittest.TestCase):
    gpu_config = {}

    def setUp(self):
        # The stand-in answers the query itself, so this runs on systems without a pseudo-terminal too.
        patcher = mock.patch.object(sco_mod, "tty_supported", lambda: True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = ConfigStore(os.path.join(self.tmp.name, "config.json"))
        self.cfg.update({"workspace": "demo-ws", "user_name": ME, "gpu": dict(self.gpu_config)})
        self.store = Store(os.path.join(self.tmp.name, "panel.db"))
        self.sco = FleetSco()
        self.now = [NOW]
        self.events = []
        self.sampler = self.make()

    def make(self, supported=True):
        # Round lengths follow the test's clock as well (the panel uses time.monotonic()).
        return GpuSampler(self.cfg, self.store, self.sco, clock=lambda: self.now[0], supported=supported,
                          emit=lambda *a, **kw: self.events.append((a, kw)), monotonic=lambda: self.now[0])

    def tearDown(self):
        self.sampler.stop()
        self.store.close()
        self.tmp.cleanup()

    def add_jobs(self, *specs):
        """``specs``: (name, uid, workers) -> registers Running workers; returns the jobs."""
        jobs = []
        for name, uid, n in specs:
            self.sco.workers[name] = [(worker_of(uid, i), "Running") for i in range(n)]
            jobs.append(running_job(name, uid, replicas=n))
        return jobs

    def feed(self, jobs):
        self.sampler.update_jobs(self.cfg.get(), jobs, self.now[0])


class RotationTests(SamplerTestCase):
    gpu_config = {"max_nodes": 2, "concurrency": 2}

    def test_every_node_gets_its_turn(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1), ("pt-aaaa0002", "u2", 1), ("pt-aaaa0003", "u3", 3))
        self.feed(jobs)
        seen, infos = set(), []
        for _ in range(3):
            info = self.sampler.run_round()
            infos.append(info)
            self.assertLessEqual(info["planned"], 2)
            self.now[0] += 300
        for name, worker in self.sco.exec_calls:
            seen.add((name, worker))
        self.assertEqual(len(seen), 5)  # all five nodes within three rounds of two
        self.assertEqual(infos[0]["sampled"], 2)
        self.assertEqual(infos[0]["nodes_total"] + 0, infos[0]["planned"] + infos[0]["skipped"])
        self.assertGreater(infos[0]["skipped"], 0)
        # The oldest attempts come first: the second round never repeats a node of the first.
        first = set(self.sco.exec_calls[:2])
        second = set(self.sco.exec_calls[2:4])
        self.assertFalse(first & second)

    def test_status_reports_the_cap_and_skips(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 4)))
        info = self.sampler.run_round()
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertEqual(st["max_nodes"], 2)
        self.assertEqual(st["round"]["planned"], 2)
        self.assertEqual(st["round"]["skipped"], 2)
        self.assertEqual(st["round"]["nodes_total"], 4)
        self.assertEqual(info["errors"], {})
        self.assertEqual(st["summary"]["gpus"], 4)


class WorkerCacheTests(SamplerTestCase):
    def test_workers_are_listed_once_per_run(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 2)))
        self.sampler.run_round()
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, ["pt-aaaa0001"])
        self.assertEqual(len(self.sco.exec_calls), 4)
        # The same name with a new uid is a new run: its workers are listed again.
        self.feed(self.add_jobs(("pt-aaaa0001", "u9", 1)))
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, ["pt-aaaa0001", "pt-aaaa0001"])
        self.assertEqual(self.sco.exec_calls[-1], ("pt-aaaa0001", worker_of("u9", 0)))

    def test_pending_and_invalid_workers_are_not_sampled(self):
        jobs = [running_job("pt-aaaa0001", "u1", replicas=3)]
        self.sco.workers["pt-aaaa0001"] = [(worker_of("u1", 0), "Running"), (worker_of("u1", 1), "Pending"),
                                           ("Bad_Name;rm", "Running")]
        self.feed(jobs)
        info = self.sampler.run_round()
        self.assertEqual(self.sco.exec_calls, [("pt-aaaa0001", worker_of("u1", 0))])
        self.assertEqual(info["not_ready"], 1)

    def test_only_my_running_jobs(self):
        other = running_job("pt-other001", "u7", user="L900000002")
        queued = dict(running_job("pt-queued01", "u8"), phase="queued")
        self.sco.workers["pt-other001"] = [(worker_of("u7", 0), "Running")]
        self.feed([other, queued])
        self.assertEqual(self.sampler.run_round()["planned"], 0)
        self.assertEqual(self.sco.worker_calls, [])
        self.assertEqual(self.sco.exec_calls, [])


class ConcurrencyTests(SamplerTestCase):
    gpu_config = {"concurrency": 2}

    def test_at_most_the_configured_number_at_once(self):
        self.sco.delay = 0.15
        self.feed(self.add_jobs(*[("pt-aaaa%04d" % i, "u%d" % i, 1) for i in range(6)]))
        info = self.sampler.run_round()
        self.assertEqual(info["sampled"], 6)
        self.assertEqual(self.sco.peak, 2)
        self.assertGreaterEqual(self.sco.beside, 3)  # in twos at least, all the way

    def test_the_sco_side_limit_holds_as_well(self):
        self.assertEqual(self.sco._tty_sem._value, sco_mod.MAX_EXEC_CONCURRENCY)


class ManualTests(SamplerTestCase):
    def test_sample_now_is_rate_limited(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        first = self.sampler.request_round()
        self.assertEqual(first, {"ok": True, "started": True, "running": False})
        second = self.sampler.request_round()
        self.assertFalse(second["ok"])
        self.assertEqual(second["reason"], "rate_limited")
        self.assertTrue(0 < second["retry_after"] <= gpu.MANUAL_MIN_INTERVAL + 1)
        self.now[0] += gpu.MANUAL_MIN_INTERVAL - 1
        self.assertEqual(self.sampler.request_round()["reason"], "rate_limited")
        self.now[0] += 2
        self.assertTrue(self.sampler.request_round()["started"])
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertEqual(st["manual_ready_at"], self.now[0] + gpu.MANUAL_MIN_INTERVAL)

    def test_a_running_round_is_not_doubled(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.sco.delay = 0.3
        t = threading.Thread(target=self.sampler.run_round)
        t.start()
        time.sleep(0.1)
        self.assertEqual(self.sampler.request_round(), {"ok": True, "started": False, "running": True})
        self.assertIsNone(self.sampler.run_round())
        t.join()
        self.assertEqual(len(self.sco.exec_calls), 1)

    def test_thread_runs_a_requested_round(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.sampler.run_round()  # the scheduled round
        self.sampler.start()
        self.sampler.request_round()
        deadline = time.monotonic() + 5
        while len(self.sco.exec_calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(self.sco.exec_calls), 2)
        self.assertTrue(self.sampler.status(self.cfg.get(), self.now[0])["round"]["manual"])


class UnavailableTests(SamplerTestCase):
    def test_unsupported_platform_never_samples(self):
        sampler = self.make(supported=False)
        sampler.update_jobs(self.cfg.get(), self.add_jobs(("pt-aaaa0001", "u1", 1)), NOW)
        self.assertIsNone(sampler.run_round())
        self.assertEqual(sampler.request_round(), {"ok": False, "reason": "unsupported"})
        st = sampler.status(self.cfg.get(), NOW)
        self.assertEqual(st["reason"], "unsupported")
        self.assertFalse(st["supported"])
        self.assertIn("暂不支持", st["reason_text"])
        self.assertEqual(self.sco.exec_calls, [])
        self.assertEqual(self.sco.worker_calls, [])
        self.assertEqual(sampler.idle_alerts(self.cfg.get()), [])

    def test_windows_has_no_pty(self):
        with mock.patch.object(sco_mod.os, "name", "nt"):
            self.assertFalse(REAL_TTY_SUPPORTED())
        with mock.patch.object(sco_mod, "tty_supported", lambda: False), \
                mock.patch.object(gpu, "tty_supported", lambda: False):
            self.assertFalse(GpuSampler(self.cfg, self.store, self.sco).supported)
            with self.assertRaises(ScoError) as ctx:
                self.sco.gpu_query("demo-ws", "pt-aaaa0001", worker_of("u1", 0))
            self.assertEqual(ctx.exception.kind, "unsupported")
        self.assertEqual(self.sco.exec_calls, [])

    def test_disabled_and_no_account(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.cfg.update({"gpu": {"enabled": False}})
        self.assertIsNone(self.sampler.run_round())
        self.assertEqual(self.sampler.request_round()["reason"], "disabled")
        self.cfg.update({"gpu": {"enabled": True}, "user_name": ""})
        self.assertEqual(self.sampler.status(self.cfg.get(), NOW)["reason"], "no_user")
        self.assertIsNone(self.sampler.run_round())
        self.assertEqual(self.sco.exec_calls, [])


class ErrorTests(SamplerTestCase):
    def test_failures_are_classified_per_node(self):
        jobs = self.add_jobs(*[("pt-aaaa000%d" % i, "u%d" % i, 1) for i in range(6)])

        def answer(name, worker):
            i = int(name[-1])
            if i == 0:
                raise ScoError("timeout", "exec 超过 45 秒没有完成")
            if i == 1:
                return "$ " + GPU_QUERY_SCRIPT + "\r\n" + MARK_BEGIN + "\r\n" + MARK_NO_SMI + "\r\n" + MARK_END + "\r\n"
            if i == 2:
                return terminal(["garbage"])
            if i == 3:
                return "Error: unable to upgrade connection\r\n"  # never reached the shell
            if i == 4:
                return terminal([row(0, "GPU-x", "55")])
            return '{"level":"error","message":"Error: 403 Forbidden"}\r\n'

        self.sco.answer = answer
        self.feed(jobs)
        info = self.sampler.run_round()
        self.assertEqual(info["sampled"], 1)
        self.assertEqual(info["failed"], 5)
        self.assertEqual(info["errors"], {"timeout": 1, "no_nvidia_smi": 1, "smi_error": 1, "login": 1, "auth": 1})
        rows = {r["job"]: r for r in self.sampler.nodes_view(self.cfg.get(), self.now[0])}
        self.assertEqual(rows["pt-aaaa0000"]["error_kind"], "timeout")
        self.assertEqual(rows["pt-aaaa0004"]["state"], "ok")
        self.assertEqual(rows["pt-aaaa0004"]["gpus"][0]["util"], 55.0)
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertEqual(st["errors"]["timeout"], 1)
        self.assertEqual(st["summary"]["gpus"], 1)

    def test_a_failed_attempt_keeps_the_last_good_figures(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.sampler.run_round()
        self.sco.answer = lambda n, w: (_ for _ in ()).throw(ScoError("timeout", "slow"))
        self.now[0] += 300
        self.sampler.run_round()
        (r,) = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertEqual(r["state"], "error")
        self.assertEqual(r["error_kind"], "timeout")
        self.assertEqual(len(r["gpus"]), 2)
        self.assertEqual(r["sampled_at"], NOW)

    def test_gone_worker_is_listed_again(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.sco.answer = lambda n, w: '{"level":"error","message":"Error: failed to get worker: 404 Not Found"}\r\n'
        self.sampler.run_round()
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, ["pt-aaaa0001", "pt-aaaa0001"])

    def test_get_workers_failure_is_counted(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1))
        self.sco._exec = lambda args, timeout: (70, "", '{"level":"error","message":"Error: 429 Too Many Requests"}')
        self.feed(jobs)
        info = self.sampler.run_round()
        self.assertEqual(info["failed"], 1)
        self.assertEqual(info["errors"], {"workers": 1})
        self.assertEqual(self.sco.exec_calls, [])


class MissedTests(SamplerTestCase):
    """What the snapshot says about nodes that could not be read."""

    def missed(self):
        return self.sampler.status(self.cfg.get(), self.now[0])["missed"]

    def test_nodes_that_could_not_be_read(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 2), ("pt-aaaa0002", "u2", 1), ("pt-aaaa0003", "u3", 1))
        self.feed(jobs)
        bad = {worker_of("u1", 1): "timeout", worker_of("u2", 0): "surprise"}

        def answer(name, worker):
            if worker in bad:
                raise ScoError(bad[worker], "10.0.0.1 said no")
            return terminal([row(0, UUID0, "70")])
        self.sco.answer = answer
        self.assertEqual(self.missed(), [])  # nothing was tried yet
        self.sampler.run_round()
        self.assertEqual(self.missed(), [
            {"run": "pt-aaaa0001:u1", "worker": worker_of("u1", 1), "t": NOW, "kind": "timeout"},
            {"run": "pt-aaaa0002:u2", "worker": worker_of("u2", 0), "t": NOW, "kind": "server"}])
        self.assertLessEqual({m["kind"] for m in self.missed()}, set(gpu.ERROR_LABELS))
        self.now[0] += 300
        bad = {worker_of("u3", 0): "login"}  # what was read before does not count, only the newest attempt
        self.sampler.run_round()
        self.assertEqual([(m["run"], m["t"], m["kind"]) for m in self.missed()], [("pt-aaaa0003:u3", NOW + 300, "login")])
        self.feed(jobs[:2])
        self.assertEqual(self.missed(), [])  # that run is over

    def test_workers_that_could_not_be_listed(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1), ("pt-aaaa0002", "u2", 1))
        self.feed(jobs)
        self.sco.workers_error = lambda name: "Error: 500 Internal Server Error" if name == "pt-aaaa0001" else None
        self.sampler.run_round()
        self.assertEqual(self.missed(), [{"run": "pt-aaaa0001:u1", "worker": "", "t": NOW, "kind": "workers"}])
        self.sco.workers_error = None
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual(self.missed(), [])

    def test_nothing_is_missed_without_sampling(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.sco.answer = lambda n, w: "nonsense"
        self.sampler.run_round()
        self.assertEqual([m["kind"] for m in self.missed()], ["login"])
        self.cfg.update({"gpu": {"enabled": False}})
        self.assertEqual(self.missed(), [])

    def test_newest_first_and_not_too_many(self):
        self.cfg.update({"gpu": {"max_nodes": 60, "concurrency": 1}})
        self.feed(self.add_jobs(*[("pt-aaaa%04d" % i, "u%04d" % i, 1) for i in range(100)]))

        def answer(name, worker):
            self.now[0] += 1
            raise ScoError("timeout", "slow")
        self.sco.answer = answer
        for _ in range(2):
            self.sampler.run_round()
        self.assertEqual(len(self.missed()), 100)  # one that is not named counts as not asked yet on the pages
        with mock.patch.object(gpu, "MAX_MISSED", 64):
            missed = self.missed()
        self.assertEqual(len(missed), 64)
        self.assertEqual([m["t"] for m in missed], sorted((m["t"] for m in missed), reverse=True))
        self.assertGreater(missed[0]["t"], NOW + 100)


class RestTextTests(unittest.TestCase):
    """How a notice names the cards that do not compute."""

    def text(self, *cards, **job):
        cards = [(worker_of("u1", w), i, Standing(state, NOW - 60 * minutes, longer))
                 for w, i, state, minutes, longer in cards]
        return gpu.rest_text(dict(running_job("pt-aaaa0001", "u1", **job), display_name="rm-7b"), cards, NOW)

    def test_one_run(self):
        self.assertEqual(self.text((0, 0, "stall", 120, False), gpus=1), "rm-7b 的卡占着显存没在算，已经 2 小时")
        self.assertEqual(self.text((0, 0, "idle", 40, False), (0, 1, "idle", 40, False), gpus=2),
                         "rm-7b 的 2 张卡空着，已经 40 分钟")
        self.assertEqual(self.text((0, 1, "idle", 40, True)), "rm-7b 的第 2 张卡空着，至少 40 分钟")
        self.assertEqual(self.text((0, 3, "idle", 40, True), (0, 5, "idle", 90, False)),
                         "rm-7b 的 2 张卡空着，最久的已经 1.5 小时")
        self.assertEqual(self.text((0, 3, "stall", 40, False), (0, 5, "idle", 40, False), (0, 6, "stall", 40, True)),
                         "rm-7b 的 3 张卡没在算，其中 2 张占着显存，至少 40 分钟")
        self.assertEqual(self.text((0, 0, "idle", .2, False), gpus=1), "rm-7b 的卡空着，已经 1 分钟")

    def test_several_nodes(self):
        self.assertEqual(self.text((1, 2, "stall", 60, False), replicas=2), "rm-7b 第 2 个节点的第 3 张卡占着显存没在算，已经 1 小时")
        self.assertEqual(self.text((1, 2, "idle", 60, False), (1, 3, "idle", 60, False), replicas=2),
                         "rm-7b 第 2 个节点的 2 张卡空着，已经 1 小时")
        self.assertEqual(self.text((0, 2, "idle", 60, False), (1, 3, "idle", 60, False), replicas=2),
                         "rm-7b 的 2 张卡空着，已经 1 小时")

    def test_names(self):
        job = dict(running_job("pt-aaaa0001", "u1", replicas=2), display_name="")
        self.assertEqual(gpu.rest_text(job, [("pt-u1-master-0", 0, Standing("idle", NOW - 600, False))], NOW),
                         "pt-aaaa0001 的第 1 张卡空着，已经 10 分钟")


class IdleTests(SamplerTestCase):
    def cards(self, *cards):
        """The answer of every node from now on: ``(utilisation, memory in MiB)`` of its cards."""
        self.sco.answer = lambda n, w: terminal([row(i, "GPU-%d" % i, util, "0", used=used)
                                                 for i, (util, used) in enumerate(cards)])

    def rounds(self, n=1, every=300):
        for _ in range(n):
            self.sampler.run_round()
            self.now[0] += every

    def bodies(self):
        return [a["body"] for a in self.sampler.idle_alerts(self.cfg.get())]

    def told(self):
        """The messages, as the collector stores them: one for a name."""
        out = {}
        for args, kw in self.events:
            out.setdefault(kw["dedupe"], args[5])
        return list(out.values())

    def keep_events(self):
        """Let the store have the events, as the collector does."""
        self.sampler.emit = lambda cfg, now, kind, level, title, body, job, dedupe: \
            self.store.add_event(now, level, kind, title, body, job, dedupe) and self.events.append((title, body, job))

    def test_two_low_samples_in_a_row(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.cards(("0", "500"), ("88", "70000"))
        self.rounds()
        (r,) = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertTrue(r["gpus"][0]["low"])
        self.assertFalse(r["gpus"][0]["maybe_idle"])
        self.assertEqual(self.bodies(), [])
        self.rounds()
        (r,) = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertTrue(r["gpus"][0]["maybe_idle"])
        self.assertFalse(r["gpus"][1]["maybe_idle"])
        self.assertEqual(self.sampler.idle_alerts(self.cfg.get()), [
            {"kind": "gpu_idle", "level": "warn", "title": "有卡没在算", "body": "exp-0001 的第 1 张卡空着，已经 10 分钟",
             "job": "pt-aaaa0001"}])
        self.assertEqual(self.sampler.status(self.cfg.get(), self.now[0])["summary"]["idle_gpus"], 1)

    def test_a_card_that_holds_its_memory(self):
        """A program that hangs: that is more frequent than an empty card, and as expensive."""
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.cards(("0", "65000"), ("1", "65000"))
        self.rounds(3)
        (r,) = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertTrue(r["gpus"][0]["low"])
        self.assertFalse(r["gpus"][0]["maybe_idle"])
        self.assertEqual(self.bodies(), ["exp-0001 的 2 张卡占着显存没在算，已经 15 分钟"])
        self.assertEqual(self.told(), ["exp-0001 的 2 张卡占着显存没在算，已经 5 分钟"])

    def test_a_busy_sample_resets_the_streak(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        for util in ("0", "50", "0"):
            self.cards((util, "500"))
            self.rounds()
        (r,) = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertEqual(r["gpus"][0]["idle_streak"], 1)
        self.assertFalse(r["gpus"][0]["maybe_idle"])
        self.assertEqual((self.bodies(), self.events), ([], []))

    def test_a_job_that_is_loading(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1), ("pt-aaaa0002", "u2", 1))
        jobs[0]["started"], jobs[1]["started"] = NOW - 60, None  # nobody knows when that one began
        self.feed(jobs)
        self.cards(("0", "500"))
        self.rounds(2)
        self.assertEqual((self.bodies(), self.events), ([], []))
        self.rounds(3)
        self.assertEqual(self.bodies(), ["exp-0001 的第 1 张卡空着，已经 25 分钟"])
        self.assertEqual(self.told(), ["exp-0001 的第 1 张卡空着，已经 15 分钟"])

    def test_a_slice_whose_use_cannot_be_read(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.cards(("[N/A]", "500"))
        self.rounds(4)
        self.assertEqual((self.bodies(), self.events), ([], []))

    def test_one_message_per_stretch_and_node(self):
        self.keep_events()
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 2), ("pt-aaaa0002", "u2", 1)))
        self.cards(("0", "65000"), ("0", "500"))
        self.rounds(5)
        self.assertEqual(sorted(self.events), [
            ("有卡没在算", "exp-0001 第 %d 个节点的 2 张卡没在算，其中 1 张占着显存，已经 5 分钟" % n, "pt-aaaa0001") for n in (1, 2)
        ] + [("有卡没在算", "exp-0002 的 2 张卡没在算，其中 1 张占着显存，已经 5 分钟", "pt-aaaa0002")])
        self.assertEqual(sorted(self.bodies()), ["exp-0001 的 4 张卡没在算，其中 2 张占着显存，已经 25 分钟",
                                                 "exp-0002 的 2 张卡没在算，其中 1 张占着显存，已经 25 分钟"])
        self.cards(("90", "65000"), ("90", "500"))
        self.rounds()
        self.cards(("90", "65000"), ("0", "500"))
        self.rounds(3)  # another stretch
        self.assertEqual(len(self.events), 6)
        self.assertEqual({body for _, body, _ in self.events[3:]}, {
            "exp-0001 第 1 个节点的第 2 张卡空着，已经 5 分钟", "exp-0001 第 2 个节点的第 2 张卡空着，已经 5 分钟",
            "exp-0002 的第 2 张卡空着，已经 5 分钟"})

    def test_one_message_however_long_it_lasts(self):
        """The verdict looks back for three days, and the samples do not go back for ever either."""
        self.keep_events()
        self.cfg.update({"gpu": {"interval_seconds": 3600}})
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1))
        self.feed(jobs)
        self.cards(("0", "500"))
        self.rounds(100, every=3600)
        self.assertEqual(self.bodies(), ["exp-0001 的第 1 张卡空着，至少 3 天"])
        self.store.prune(1, self.now[0])
        self.rounds(3, every=3600)
        self.sampler.stop()
        self.sampler = self.make()  # and not after a restart
        self.keep_events()
        self.feed(jobs)
        self.rounds(3, every=3600)
        self.assertEqual([body for _, body, _ in self.events], ["exp-0001 的第 1 张卡空着，已经 1 小时"])

    def test_one_whose_beginning_nobody_saw(self):
        self.keep_events()
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1))
        jobs[0]["started"] = NOW - 86400
        self.feed(jobs)
        self.cards(("0", "500"))
        self.rounds(6)
        self.assertEqual([body for _, body, _ in self.events], ["exp-0001 的第 1 张卡空着，至少 5 分钟"])

    def test_only_when_turned_on(self):
        self.cfg.update({"notify": {"gpu_idle": False}})
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.cards(("0", "500"))
        self.rounds(3)
        self.assertEqual((len(self.bodies()), self.events), (1, []))

    def test_the_verdict_is_that_of_the_pages(self):
        rng = random.Random(7)
        jobs = self.add_jobs(*[("pt-aaaa%04d" % i, "u%d" % i, 1 + i % 2) for i in range(12)])
        for j in jobs:
            j["started"] = NOW - rng.choice((0, 600, 3600, 86400))
        self.feed(jobs)
        level = {}

        def answer(name, worker):
            rows = []
            for i in range(2):
                old = level.get((worker, i), (80, 60000))
                level[worker, i] = old if rng.random() < .8 else (rng.choice((0, 3, 40, 90)), rng.choice((100, 60000)))
                rows.append(row(i, "GPU-%d" % i, str(level[worker, i][0]), "0", used=str(level[worker, i][1])))
            return terminal(rows)
        self.sco.answer = answer
        seen = set()
        for _ in range(60):
            if rng.random() < .9:  # else the computer slept
                self.rounds()
            else:
                self.now[0] += rng.choice((600, 4000))
            cfg, now = self.cfg.get(), self.now[0]
            runs = [mock.Mock(key="%s:%s" % (j["name"], j["uid"]), phase="running", ended=None, gpus=j["gpus"],
                              started=j["started"], created=j["created"], user=ME, quota="SPOT", cluster="c") for j in jobs]
            for run, j in zip(runs, jobs):
                run.name, run.uid, run.display_name = j["name"], j["uid"], j["display_name"]
            page = analytics.matrix_answer(runs, self.store.gpu_samples_since(analytics.matrix_since(now, 24)),
                                           mock.Mock(of=lambda *a: "p", projects=lambda: []), now, 24, ME,
                                           cfg["gpu"]["interval_seconds"],
                                           older=analytics.LookBack(self.store.gpu_samples_since, now))
            want = {(c["key"], c["state"], c["low_since"]) for c in page["cards"] if c["state"] in ("idle", "stall")}
            got = {(analytics.card_key(node, i), v.state, round(v.low_since))
                   for node, _, cards in self.sampler._at_rest(cfg, now) for _, i, v in cards}
            self.assertEqual(got, {(k, st, round(t)) for k, st, t in want})
            seen |= {st for _, st, _ in want}
        self.assertEqual(seen, {"idle", "stall"})

    def test_a_store_that_cannot_be_read(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.cards(("0", "500"))
        self.rounds(2)
        with mock.patch.object(self.store, "gpu_samples_since", side_effect=OSError("gone")), \
                self.assertLogs("scpanel.gpu", "ERROR"):
            self.assertEqual(self.bodies(), [])


class PersistenceTests(SamplerTestCase):
    def test_trend_and_details_are_saved_and_read_back(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1))
        self.feed(jobs)
        self.sampler.run_round()
        points = self.store.gpu_history_since(0)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0]["gpus"], 2)
        self.assertEqual(points[0]["util"], 70.0)
        # A new copy (for example after a restart) shows the saved figures without sampling.
        fresh = self.make()
        fresh.update_jobs(self.cfg.get(), jobs, self.now[0] + 60)
        st = fresh.status(self.cfg.get(), self.now[0] + 60)
        self.assertEqual(st["summary"]["gpus"], 2)
        self.assertEqual(st["round"]["sampled"], 1)
        self.assertFalse(fresh._due(self.cfg.get(), self.now[0] + 60))
        self.assertTrue(fresh._due(self.cfg.get(), self.now[0] + 301))
        self.assertEqual(len(self.sco.exec_calls), 1)

    def test_every_card_is_saved_with_the_round(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 2), ("pt-bbbb0001", "u2", 1)))

        def answer(name, worker):
            if name == "pt-bbbb0001" and self.now[0] > NOW:
                raise ScoError("server", "gone")
            return terminal([row(i, "GPU-%s-%d" % (worker[-3:], i), str(10 * i), used="40779", temp="6%d" % i)
                             for i in range(2)])
        self.sco.answer = answer
        self.sampler.run_round()
        first = "pt-aaaa0001:u1|pt-u1-worker-0"
        rows = self.store.gpu_samples_since(0)
        self.assertEqual([(r[1], r[2]) for r in rows], [(n, i) for n in (
            first, "pt-aaaa0001:u1|pt-u1-worker-1", "pt-bbbb0001:u2|pt-u2-worker-0") for i in range(2)])
        self.assertEqual(rows[1], (NOW, first, 1, "pt-aaaa0001:u1", 10.0, 50.0, 61.0, 471.4))
        # The time is that of the point of the trend. A node that did not answer has no reading.
        self.now[0] += 300
        self.sampler.run_round()
        rows = [r for r in self.store.gpu_samples_since(0) if r[0] > NOW]
        self.assertEqual({r[3] for r in rows}, {"pt-aaaa0001:u1"})
        self.assertEqual({r[0] for r in rows}, {self.store.gpu_history_since(0)[-1]["t"]})

    def test_a_round_that_cannot_be_saved_leaves_nothing_behind(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        with mock.patch.object(gpu, "card_samples", lambda records: [("node", 0)]):
            self.sampler.run_round()
        self.assertEqual((self.store.gpu_history_since(0), self.store.latest_gpu_nodes(0),
                          self.store.gpu_samples_since(0), self.store.kv_get("ws:gpu_round")), ([], [], [], None))
        # The figures are there all the same.
        self.assertEqual(self.sampler.status(self.cfg.get(), self.now[0])["summary"]["gpus"], 2)

    def test_nodes_that_say_something_about_now(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1), ("pt-aaaa0002", "u2", 1))
        self.feed(jobs)
        self.assertEqual(self.sampler.fresh_nodes(self.cfg.get(), NOW), [])
        self.sampler.run_round()

        def fresh(t):
            return sorted(n["job"] for n in self.sampler.fresh_nodes(self.cfg.get(), t))
        self.assertEqual((fresh(NOW + 900), fresh(NOW + 901)), (["pt-aaaa0001", "pt-aaaa0002"], []))
        self.feed(jobs[1:])  # the other one has ended
        self.assertEqual(fresh(NOW), ["pt-aaaa0002"])
        self.cfg.update({"gpu": {"enabled": False}})
        self.assertEqual(fresh(NOW), [])

    def test_another_copy_sampling_recently_skips_this_round(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1))
        self.feed(jobs)
        other = self.make()
        other.update_jobs(self.cfg.get(), jobs, self.now[0])
        other.run_round()
        self.now[0] += 30
        self.assertFalse(self.sampler._due(self.cfg.get(), self.now[0]))
        self.assertEqual(self.sampler.status(self.cfg.get(), self.now[0])["summary"]["gpus"], 2)

    def test_details_older_than_the_detail_window_are_pruned(self):
        self.feed(self.add_jobs(("pt-aaaa0001", "u1", 1)))
        self.sampler.run_round()
        self.store.prune(NOW - 14 * 86400, detail_cutoff=NOW + 1)
        self.assertEqual(self.store.latest_gpu_nodes(0), [])
        self.assertEqual(len(self.store.gpu_history_since(0)), 1)

    def test_ended_jobs_are_forgotten(self):
        jobs = self.add_jobs(("pt-aaaa0001", "u1", 1), ("pt-aaaa0002", "u2", 1))
        self.feed(jobs)
        self.sampler.run_round()
        self.feed(jobs[1:])
        rows = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertEqual([r["job"] for r in rows], ["pt-aaaa0002"])
        self.assertEqual(self.sampler.status(self.cfg.get(), self.now[0])["summary"]["gpus"], 2)


class WorkerListBudgetTests(SamplerTestCase):
    gpu_config = {"max_nodes": 2}

    def pending_jobs(self, n):
        jobs = []
        for i in range(n):
            name, uid = "pt-bbbb%04d" % i, "v%d" % i
            self.sco.workers[name] = [(worker_of(uid, 0), "Pending")]
            jobs.append(running_job(name, uid))
        return jobs

    def test_get_workers_calls_stay_within_max_nodes(self):
        self.feed(self.pending_jobs(10))
        for _ in range(3):
            before = len(self.sco.worker_calls)
            info = self.sampler.run_round()
            self.assertEqual(len(self.sco.worker_calls) - before, 2)
            self.assertEqual(info["worker_lists"], 2)
            self.assertEqual(info["planned"], 0)
            self.now[0] += 300
        # Runs are listed in turn: three rounds of two reach six different runs.
        self.assertEqual(len(set(self.sco.worker_calls)), 6)

    def test_pending_and_failed_lists_wait_for_the_next_round(self):
        jobs = self.pending_jobs(1) + [running_job("pt-cccc0001", "w1")]
        self.sco.workers_error = lambda name: "Error: context deadline exceeded" if name == "pt-cccc0001" else None
        self.feed(jobs)
        info = self.sampler.run_round()
        self.assertEqual(info["worker_lists"], 2)
        self.assertEqual(info["errors"], {"workers": 1})
        self.assertEqual(info["not_ready"], 1)
        # A "sample now" a minute later reuses both answers instead of asking again.
        self.now[0] += 60
        info = self.sampler.run_round(manual=True)
        self.assertEqual(info["worker_lists"], 0)
        self.assertEqual(info["errors"], {"workers": 1})
        self.assertEqual(info["not_ready"], 1)
        self.assertEqual(len(self.sco.worker_calls), 2)
        # The next scheduled round lists them again.
        self.now[0] += 300
        self.assertEqual(self.sampler.run_round()["worker_lists"], 2)

    def test_authentication_failure_stops_the_listing(self):
        self.sco.workers_error = lambda name: "Error: 401 Unauthorized"
        self.feed(self.pending_jobs(10))
        info = self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, ["pt-bbbb0000"])
        self.assertEqual(info["aborted"], "auth")
        self.assertEqual(info["failed"], 1)
        self.assertEqual(info["skipped"], 9)
        self.assertEqual(self.sco.exec_calls, [])

    def test_late_worker_is_sampled_in_the_next_round(self):
        name, uid = "pt-dddd0001", "x1"
        self.sco.workers[name] = [(worker_of(uid, 0), "Running"), (worker_of(uid, 1), "Pending")]
        self.feed([running_job(name, uid, replicas=2)])
        self.assertEqual(self.sampler.run_round()["not_ready"], 1)
        self.sco.workers[name] = [(worker_of(uid, 0), "Running"), (worker_of(uid, 1), "Running")]
        self.now[0] += 300
        self.sampler.run_round()
        self.assertIn((name, worker_of(uid, 1)), self.sco.exec_calls)
        # Once every worker is Running the list is kept for the rest of the run.
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, [name, name])


class CpuJobTests(SamplerTestCase):
    def test_cpu_only_jobs_are_never_listed_or_sampled(self):
        cpu = dict(running_job("pt-eeee0001", "c1"), gpus=0, mig=0, node_gpus=[[0, 1]])
        mig = dict(running_job("pt-eeee0002", "c2"), gpus=0, mig=2, node_gpus=[[0, 1]])
        self.sco.workers["pt-eeee0001"] = [(worker_of("c1", 0), "Running")]
        self.sco.workers["pt-eeee0002"] = [(worker_of("c2", 0), "Running")]
        self.feed([cpu, mig])
        info = self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, ["pt-eeee0002"])
        self.assertEqual(self.sco.exec_calls, [("pt-eeee0002", worker_of("c2", 0))])
        self.assertEqual(info["nodes_total"], 1)

    def test_workers_without_accelerators_are_skipped(self):
        name, uid = "pt-eeee0003", "c3"
        self.sco.workers[name] = [("pt-%s-launcher-0" % uid, "Running", "N6lS(加速芯片:0, vCPU:4核, 内存:16GiB)"),
                                  (worker_of(uid, 0), "Running", "N6lS(加速芯片:8, vCPU:96核, 内存:900GiB)"),
                                  (worker_of(uid, 1), "Running", "N6lS(加速芯片:10, vCPU:96核)")]
        self.feed([dict(running_job(name, uid, replicas=2), node_gpus=[[0, 1], [8, 2]])])
        info = self.sampler.run_round()
        self.assertEqual(sorted(w for _, w in self.sco.exec_calls), [worker_of(uid, 0), worker_of(uid, 1)])
        self.assertEqual(info["errors"], {})


class AbortTests(SamplerTestCase):
    gpu_config = {"concurrency": 1}

    def test_authentication_failure_ends_the_round(self):
        self.feed(self.add_jobs(*[("pt-ffff%04d" % i, "a%d" % i, 1) for i in range(6)]))
        self.sco.answer = lambda n, w: '{"level":"error","message":"Error: failed to exec: 401 Unauthorized"}\r\n'
        info = self.sampler.run_round()
        self.assertEqual(len(self.sco.exec_calls), 1)
        self.assertEqual(info["aborted"], "auth")
        self.assertEqual((info["failed"], info["skipped"]), (1, 5))
        # The nodes that were not tried keep their turn for the next round.
        self.now[0] += 300
        self.sco.answer = None
        info = self.sampler.run_round()
        self.assertEqual(info["sampled"], 6)
        self.assertIsNone(info["aborted"])

    def test_rate_limit_ends_the_round(self):
        self.feed(self.add_jobs(*[("pt-ffff%04d" % i, "a%d" % i, 1) for i in range(4)]))
        self.sco.answer = lambda n, w: '{"level":"error","message":"Error: 429 Too Many Requests"}\r\n'
        info = self.sampler.run_round()
        self.assertEqual(len(self.sco.exec_calls), 1)
        self.assertEqual(info["aborted"], "rate_limited")

    def test_other_failures_do_not(self):
        self.feed(self.add_jobs(*[("pt-ffff%04d" % i, "a%d" % i, 1) for i in range(4)]))
        self.sco.answer = lambda n, w: (_ for _ in ()).throw(ScoError("timeout", "slow"))
        info = self.sampler.run_round()
        self.assertEqual(len(self.sco.exec_calls), 4)
        self.assertIsNone(info["aborted"])


class ReplacedWorkerTests(SamplerTestCase):
    def test_a_replaced_worker_does_not_linger(self):
        name = "pt-aaaa0001"
        self.sco.workers[name] = [("pt-u1-worker-0", "Running")]
        self.feed([running_job(name, "u1")])
        self.sampler.run_round()
        # The worker is replaced; the old name now answers 404.
        self.sco.workers[name] = [("pt-u1-worker-0x", "Running")]
        self.sco.answer = lambda n, w: ('{"level":"error","message":"Error: failed to get worker: 404 Not Found"}\r\n'
                                        if w == "pt-u1-worker-0" else terminal([row(0, "GPU-z", "50")]))
        for _ in range(3):
            self.now[0] += 300
            self.sampler.run_round()
        rows = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertEqual([(r["worker"], r["state"]) for r in rows], [("pt-u1-worker-0x", "ok")])
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertEqual(st["errors"], {})
        self.assertEqual(st["summary"]["nodes"], 1)

    def test_an_empty_list_forgets_nothing(self):
        name = "pt-aaaa0001"
        self.sco.workers[name] = [("pt-u1-worker-0", "Running")]
        self.feed([running_job(name, "u1")])
        self.sampler.run_round()
        self.sco.workers[name] = []
        self.sampler._workers.clear()
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual([r["worker"] for r in self.sampler.nodes_view(self.cfg.get(), self.now[0])],
                         ["pt-u1-worker-0"])


class FreshSpanTests(SamplerTestCase):
    gpu_config = {"max_nodes": 2, "interval_seconds": 300}

    def test_every_node_counts_when_a_rotation_takes_many_rounds(self):
        self.feed(self.add_jobs(*[("pt-gggg%04d" % i, "g%d" % i, 1) for i in range(10)]))
        for _ in range(8):
            self.sampler.run_round()
            self.now[0] += 300
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertEqual(st["summary"]["nodes"], 10)
        self.assertGreaterEqual(st["fresh_seconds"], 6 * 300)
        rows = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        self.assertEqual(len(rows), 10)
        self.assertFalse(any(r["stale"] for r in rows))
        self.assertEqual(self.store.gpu_history_since(0)[-1]["nodes"], 10)

    def test_span_is_at_least_three_intervals_and_capped_by_the_detail_window(self):
        cfg = self.cfg.get()
        self.assertEqual(self.sampler._fresh_span(cfg), 900)
        self.assertEqual(self.sampler._fresh_span(cfg, known=10), 6 * 300)
        self.assertEqual(self.sampler._fresh_span(cfg, known=10000), gpu.DETAIL_RETENTION)
        # A round up to half an interval long leaves the period at one interval.
        self.assertEqual(self.sampler._fresh_span(cfg, known=10, took=150), 6 * 300)
        # A longer round is followed by half an interval of rest: the period is its length
        # plus 150 s, and the span covers the rotation in those periods.
        slow = dict(cfg, gpu=dict(cfg["gpu"], timeout_seconds=300, concurrency=1))
        # Two execs one at a time; two get-workers calls, the first one alone.
        self.assertEqual(self.sampler.round_cap(slow), 2 * 309 + 2 * 120)
        self.assertEqual(self.sampler._fresh_span(slow, known=10, took=600), 6 * 750)
        # A length beyond what these settings allow (a clock that counted a sleep) is capped.
        self.assertEqual(self.sampler._fresh_span(slow, known=10, took=10 ** 6), 6 * (858 + 150))
        # Rounds of hours: the span stays at least three periods, beyond the six-hour window.
        huge = dict(cfg, gpu=dict(cfg["gpu"], timeout_seconds=300, concurrency=1, max_nodes=200))
        self.assertEqual(self.sampler._fresh_span(huge, known=200, took=4 * 3600), 3 * (4 * 3600 + 150))


class LongRoundTests(SamplerTestCase):
    """Rounds that take longer than the interval (one node at a time, slow exec)."""
    gpu_config = {"max_nodes": 4, "concurrency": 1, "interval_seconds": 300, "timeout_seconds": 300}

    def test_every_node_stays_current_when_rounds_outlast_the_interval(self):
        jobs = self.add_jobs(*[("pt-llll%04d" % i, "l%d" % i, 1) for i in range(10)])

        def slow(name, worker):
            self.now[0] += 200  # one exec; four of them make a round of 800 s
            return terminal([row(0, "GPU-" + worker[-14:], "70", used="40000")])

        self.sco.answer = slow
        self.feed(jobs)
        worst = []
        for k in range(9):
            while not self.sampler._due(self.cfg.get(), self.now[0]):
                self.now[0] += 10
            info = self.sampler.run_round()
            self.assertEqual(info["finished_at"] - info["started_at"], 800)
            if k >= 3:  # every node has had its turn by then
                st = self.sampler.status(self.cfg.get(), self.now[0])
                rows = self.sampler.nodes_view(self.cfg.get(), self.now[0])
                worst.append((st["summary"]["nodes"], sum(1 for r in rows if r["stale"]),
                              self.store.gpu_history_since(0)[-1]["nodes"]))
        self.assertEqual(set(worst), {(10, 0, 10)})
        # After a restart the saved round's length is used as well.
        fresh = self.make()
        fresh.update_jobs(self.cfg.get(), jobs, self.now[0])
        self.assertEqual(fresh.status(self.cfg.get(), self.now[0])["summary"]["nodes"], 10)


class OtherCopyTests(SamplerTestCase):
    """Two copies of the panel on one data directory, each with its own database connection."""
    gpu_config = {"interval_seconds": 120, "concurrency": 3}

    def setUp(self):
        SamplerTestCase.setUp(self)
        self.store_b = Store(os.path.join(self.tmp.name, "panel.db"))
        self.sco_b = FleetSco()
        self.sampler_b = GpuSampler(self.cfg, self.store_b, self.sco_b, clock=lambda: self.now[0], supported=True)

    def tearDown(self):
        self.sampler_b.stop()
        self.store_b.close()
        SamplerTestCase.tearDown(self)

    def test_no_second_round_while_the_other_copy_samples(self):
        jobs = self.add_jobs(*[("pt-hhhh%04d" % i, "h%d" % i, 1) for i in range(4)])
        self.sco_b.workers = dict(self.sco.workers)
        gate, entered = threading.Event(), threading.Event()

        def slow(name, worker):
            entered.set()
            gate.wait(10)
            return terminal([row(0, "GPU-s", "60")])

        self.sco.answer = slow
        self.feed(jobs)
        self.sampler_b.update_jobs(self.cfg.get(), jobs, self.now[0])
        t = threading.Thread(target=self.sampler.run_round)
        t.start()
        try:
            self.assertTrue(entered.wait(5))
            self.now[0] += 130  # longer than the interval: A's round is still going
            self.assertFalse(self.sampler_b._due(self.cfg.get(), self.now[0]))
            self.assertEqual(self.sampler_b.request_round(), {"ok": True, "started": False, "running": True})
            st = self.sampler_b.status(self.cfg.get(), self.now[0])
            self.assertEqual((st["running"], st["elsewhere"], st["next_round_at"]), (False, True, None))
            self.sampler_b._jobs_ready = True
            self.sampler_b._tick()
            self.assertEqual(self.sco_b.exec_calls, [])
        finally:
            gate.set()
            t.join(10)
        # Once A has saved its round, B goes by A's round: one interval from its start and
        # half an interval from its end (A's round took 130 s, longer than half of 120 s).
        self.assertFalse(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0]))
        st = self.sampler_b.status(self.cfg.get(), self.now[0])
        self.assertFalse(st["elsewhere"])
        self.assertEqual(st["next_round_at"], self.now[0] + 60)
        self.assertFalse(self.sampler_b._due(self.cfg.get(), self.now[0] + 59))
        self.assertTrue(self.sampler_b._due(self.cfg.get(), self.now[0] + 60))

    def test_a_copy_quitting_mid_round_takes_back_its_mark(self):
        jobs = self.add_jobs(("pt-hhhh0001", "h1", 1))
        gate, entered = threading.Event(), threading.Event()

        def slow(name, worker):
            entered.set()
            gate.wait(10)
            raise ScoError("server", "panel is quitting")

        self.sco.answer = slow
        self.feed(jobs)
        self.sampler_b.update_jobs(self.cfg.get(), jobs, self.now[0])
        t = threading.Thread(target=self.sampler.run_round)
        t.start()
        self.assertTrue(entered.wait(5))
        self.assertTrue(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0] + 10))
        self.sampler.stop(join=False)
        gate.set()
        t.join(10)
        self.assertIsNone(self.store.kv_get("ws:gpu_round_at"))
        self.assertFalse(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0] + 10))
        self.assertTrue(self.sampler_b._due(self.cfg.get(), self.now[0] + 10))

    def gone_pid(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        return proc.pid

    def mark(self, pid, alive):
        return {"t": NOW - 30, "pid": pid, "host": gpu._HOST, "alive": alive}

    @unittest.skipUnless(os.name == "posix", "process ids are checked on macOS and Linux")
    def test_a_copy_killed_mid_round_does_not_hold_up_the_next_start(self):
        # The previous run of this panel was killed in the middle of a round: its mark is
        # still there, newer than the last saved round, and its process is gone.
        jobs = self.add_jobs(*[("pt-hhhh%04d" % i, "h%d" % i, 1) for i in range(3)])
        self.store.kv_set("ws:gpu_round_at", self.mark(self.gone_pid(), NOW - 5))
        restarted = self.make()
        restarted.update_jobs(self.cfg.get(), jobs, self.now[0])
        st = restarted.status(self.cfg.get(), self.now[0])
        self.assertFalse(st["elsewhere"])
        self.assertEqual(st["next_round_at"], self.now[0])
        self.assertTrue(restarted.request_round()["started"])
        self.assertIsNone(self.store.kv_get("ws:gpu_round_at"))  # taken back for the dead copy
        restarted._tick()
        self.assertEqual(len(self.sco.exec_calls), 3)
        self.assertEqual(self.store.kv_get("ws:gpu_round_at")["pid"], os.getpid())

    def test_a_mark_that_is_not_refreshed_expires(self):
        # Same process id (it exists), but no step of that round for longer than mark_limit:
        # the copy hangs, or its process id now belongs to something else.
        jobs = self.add_jobs(("pt-hhhh0001", "h1", 1))
        self.sampler_b.update_jobs(self.cfg.get(), jobs, self.now[0])
        limit = self.sampler_b.mark_limit(self.cfg.get())
        self.assertLess(limit, 600)
        self.store.kv_set("ws:gpu_round_at", self.mark(os.getpid(), NOW - 10))
        self.assertTrue(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0]))
        self.assertEqual(self.sampler_b.request_round(), {"ok": True, "started": False, "running": True})
        st = self.sampler_b.status(self.cfg.get(), self.now[0])
        self.assertTrue(st["elsewhere"])
        self.assertIsNone(st["next_round_at"])
        self.assertFalse(self.sampler_b._due(self.cfg.get(), NOW - 10 + limit - 1))
        self.assertTrue(self.sampler_b._due(self.cfg.get(), NOW - 10 + limit + 1))
        # A bare start time (early builds) counts as refreshed at the start.
        self.store.kv_set("ws:gpu_round_at", self.now[0])
        self.assertTrue(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0] + limit - 1))
        self.assertFalse(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0] + limit + 1))

    def test_a_long_worker_listing_keeps_the_round_marked(self):
        # Listing the workers of many new runs can take longer than any fixed round length:
        # each get-workers call refreshes the mark, so the other copy keeps waiting.
        self.cfg.update({"gpu": {"max_nodes": 20, "concurrency": 6}})
        jobs = self.add_jobs(*[("pt-hhhh%04d" % i, "h%d" % i, 1) for i in range(20)])
        self.sco_b.workers = dict(self.sco.workers)
        listed = self.sco._exec

        def slow_list(args, timeout):
            self.now[0] += 50
            return listed(args, timeout)

        self.sco._exec = slow_list
        gate, entered = threading.Event(), threading.Event()

        def first_exec(name, worker):
            entered.set()
            gate.wait(10)
            return terminal([row(0, "GPU-s", "60")])

        self.sco.answer = first_exec
        self.feed(jobs)
        self.sampler_b.update_jobs(self.cfg.get(), jobs, self.now[0])
        t = threading.Thread(target=self.sampler.run_round)
        t.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertGreaterEqual(self.now[0] - NOW, 1000)  # 20 listings of 50 s each
            self.assertGreater(self.now[0] - NOW, self.sampler_b.mark_limit(self.cfg.get()))
            self.assertTrue(self.sampler_b._round_elsewhere(self.cfg.get(), self.now[0]))
            self.sampler_b._jobs_ready = True
            self.sampler_b._tick()
            self.assertEqual(self.sco_b.exec_calls, [])
        finally:
            gate.set()
            t.join(10)


class AccountSwitchTests(SamplerTestCase):
    """The account changes while a round of the old account runs (what Collector._check_context does)."""
    gpu_config = {"concurrency": 1}

    def switch(self):
        self.cfg.update({"user_name": "L900000002"})
        self.sampler.reset(forget_saved=True)
        self.store.reset_gpu_data()
        self.sampler.update_jobs(self.cfg.get(), [], self.now[0])  # no running jobs yet

    def test_the_old_round_is_dropped(self):
        self.feed(self.add_jobs(*[("pt-oooo%04d" % i, "o%d" % i, 1) for i in range(3)]))
        gate, entered = threading.Event(), threading.Event()

        def slow(name, worker):
            entered.set()
            gate.wait(10)
            return terminal([row(0, "GPU-s", "60")])

        self.sco.answer = slow
        result = []
        t = threading.Thread(target=lambda: result.append(self.sampler.run_round()))
        t.start()
        self.assertTrue(entered.wait(5))
        self.switch()
        gate.set()
        t.join(10)
        self.assertEqual(result, [None])
        self.assertEqual(len(self.sco.exec_calls), 1)  # the rest of the old account's nodes are not run
        self.assertEqual(self.store.gpu_history_since(0), [])
        self.assertEqual(self.store.latest_gpu_nodes(0), [])
        self.assertIsNone(self.store.kv_get("ws:gpu_round"))
        self.assertIsNone(self.store.kv_get("ws:gpu_round_at"))
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertIsNone(st["round"])
        self.assertFalse(st["running"])
        self.assertEqual(st["nodes_known"], 0)
        self.assertEqual(self.events, [])

    def test_workers_listed_for_the_old_account_are_not_kept(self):
        self.feed(self.add_jobs(("pt-oooo0001", "o1", 2)))
        gate, entered = threading.Event(), threading.Event()
        listed = self.sco._exec

        def slow_list(args, timeout):
            entered.set()
            gate.wait(10)
            return listed(args, timeout)

        self.sco._exec = slow_list
        t = threading.Thread(target=self.sampler.run_round)
        t.start()
        self.assertTrue(entered.wait(5))
        self.switch()
        gate.set()
        t.join(10)
        self.assertEqual(self.sco.exec_calls, [])
        self.assertEqual(self.sampler._workers, {})
        self.assertEqual(self.sampler._attempted, {})
        self.assertEqual(self.sampler.status(self.cfg.get(), self.now[0])["nodes_known"], 0)


class ParallelListingTests(SamplerTestCase):
    """get-workers calls of a round run together, LIST_CONCURRENCY at a time."""
    gpu_config = {"concurrency": 3}

    def test_workers_are_listed_in_parallel_after_one_call_alone(self):
        self.sco.list_delay = 0.15
        self.feed(self.add_jobs(*[("pt-pppp%04d" % i, "p%d" % i, 1) for i in range(8)]))
        info = self.sampler.run_round()
        self.assertEqual(info["worker_lists"], 8)
        self.assertEqual(info["sampled"], 8)
        self.assertEqual(self.sco.list_peak, gpu.LIST_CONCURRENCY)
        self.assertLess(gpu.LIST_CONCURRENCY, sco_mod.MAX_CONCURRENCY)  # one slot stays for the collection
        # The first call ran alone; the other seven together.
        first = self.sco.list_log[0][1]
        self.assertEqual(self.sco.list_log[:2], [("start", first), ("end", first)])
        self.assertGreaterEqual(self.sco.list_beside, 3)

    def test_a_run_counts_as_its_nodes_when_choosing_what_to_list(self):
        self.cfg.update({"gpu": {"max_nodes": 3}})
        big = running_job("pt-pppp0100", "q0", replicas=3)
        self.sco.workers["pt-pppp0100"] = [(worker_of("q0", i), "Running") for i in range(3)]
        small = self.add_jobs(("pt-pppp0101", "q1", 1))
        self.feed([big] + small)
        info = self.sampler.run_round()
        # The first run fills the round on its own, so the second one is not listed yet.
        self.assertEqual(self.sco.worker_calls, ["pt-pppp0100"])
        self.assertEqual((info["planned"], info["skipped"], info["nodes_total"]), (3, 1, 4))
        self.now[0] += 300
        self.sampler.run_round()
        self.assertEqual(self.sco.worker_calls, ["pt-pppp0100", "pt-pppp0101"])
        self.assertIn(("pt-pppp0101", worker_of("q1", 0)), self.sco.exec_calls)


class PauseTests(SamplerTestCase):
    """A round longer than half an interval is followed by half an interval without sampling."""
    gpu_config = {"max_nodes": 4, "concurrency": 1, "interval_seconds": 300, "timeout_seconds": 300}

    def slow(self, seconds):
        def answer(name, worker):
            self.now[0] += seconds
            return terminal([row(0, "GPU-" + worker[-14:], "70", used="40000")])
        return answer

    def test_a_long_round_is_not_followed_by_the_next_one_at_once(self):
        self.sco.answer = self.slow(200)
        self.feed(self.add_jobs(("pt-wwww0001", "w1", 1), ("pt-wwww0002", "w2", 1)))
        info = self.sampler.run_round()
        start, end = info["started_at"], info["finished_at"]
        self.assertEqual(end - start, 400)  # longer than the interval
        cfg = self.cfg.get()
        self.assertEqual(self.sampler.status(cfg, end)["next_round_at"], end + 150)
        self.assertFalse(self.sampler._due(cfg, end))
        self.assertFalse(self.sampler._due(cfg, end + 149))
        self.assertTrue(self.sampler._due(cfg, end + 150))
        # The period between starts is the round plus the pause; the span covers it.
        self.assertEqual(self.sampler.status(cfg, end)["fresh_seconds"], 3 * (400 + 150))

    def test_a_short_round_keeps_the_interval(self):
        self.sco.answer = self.slow(50)
        self.feed(self.add_jobs(("pt-wwww0001", "w1", 1)))
        info = self.sampler.run_round()
        cfg = self.cfg.get()
        self.assertEqual(self.sampler.status(cfg, info["finished_at"])["next_round_at"], info["started_at"] + 300)
        self.assertFalse(self.sampler._due(cfg, info["started_at"] + 299))
        self.assertTrue(self.sampler._due(cfg, info["started_at"] + 300))

    def test_the_pause_holds_after_a_restart(self):
        self.sco.answer = self.slow(200)
        jobs = self.add_jobs(("pt-wwww0001", "w1", 1), ("pt-wwww0002", "w2", 1))
        self.feed(jobs)
        end = self.sampler.run_round()["finished_at"]
        again = self.make()
        again.update_jobs(self.cfg.get(), jobs, end + 10)
        self.assertFalse(again._due(self.cfg.get(), end + 149))
        self.assertTrue(again._due(self.cfg.get(), end + 150))


class SleepTests(SamplerTestCase):
    """The computer sleeps in the middle of a round: the wall clock jumps, the round's own
    clock (time.monotonic()) does not, or at most up to what the settings allow."""
    gpu_config = {"max_nodes": 5, "interval_seconds": 300, "concurrency": 1}

    def make(self, supported=True):
        self.mono = [0.0]
        return GpuSampler(self.cfg, self.store, self.sco, clock=lambda: self.now[0], supported=supported,
                          monotonic=lambda: self.mono[0])

    def run_with_sleep(self, mono_jump):
        jobs = self.add_jobs(*[("pt-zzzz%04d" % i, "z%d" % i, 1) for i in range(10)])
        idle = lambda name, worker: terminal([row(0, "GPU-" + worker[-14:], "1", used="100")])
        self.sco.answer = idle
        self.feed(jobs)
        for _ in range(4):  # every node twice, so they read as possibly idle
            self.sampler.run_round()
            self.now[0] += 300
            self.mono[0] += 300
        slept = []

        def sleep_once(name, worker):
            if not slept:
                self.now[0] += 8 * 3600
                self.mono[0] += mono_jump
                slept.append(self.sampler.status(self.cfg.get(), self.now[0])["fresh_seconds"])
            return idle(name, worker)

        self.sco.answer = sleep_once
        self.sampler.run_round()
        self.during = slept[0]  # the span while the round was still running
        return self.sampler.status(self.cfg.get(), self.now[0])

    def check(self, st):
        rows = self.sampler.nodes_view(self.cfg.get(), self.now[0])
        # The round's first node was read as the computer went to sleep, the other four after.
        old = [r for r in rows if r["sampled_at"] < self.now[0] - 3600]
        self.assertEqual(len(old), 6)
        self.assertTrue(all(r["stale"] for r in old))
        self.assertEqual(st["summary"]["nodes"], 4)  # only readings after the sleep count
        # What a card does now does not follow from the readings of eight hours ago: it takes two new ones.
        self.assertEqual(self.sampler.idle_alerts(self.cfg.get()), [])
        for alerts in (0, 5):  # the other five nodes, then those of the round with the sleep again
            self.now[0] += 300
            self.mono[0] += 300
            self.sampler.run_round()
            found = {a["body"] for a in self.sampler.idle_alerts(self.cfg.get())}
            self.assertEqual(len(found), alerts)
        self.assertTrue(all("至少 10 分钟" in body for body in found), found)

    def test_a_sleep_does_not_stretch_the_span(self):
        st = self.run_with_sleep(0.0)
        self.assertEqual((self.during, st["fresh_seconds"]), (900, 900))
        self.check(st)

    def test_a_clock_that_counts_the_sleep_is_capped(self):
        st = self.run_with_sleep(8 * 3600.0)
        cap = self.sampler.round_cap(self.cfg.get())
        self.assertLess(cap, 3600)
        self.assertEqual((self.during, st["fresh_seconds"]), (3 * (cap + 150), 3 * (cap + 150)))
        self.check(st)


class RefillTests(SamplerTestCase):
    """Runs listed this round fill fewer places than expected: more runs are listed."""
    gpu_config = {"max_nodes": 8}

    def test_room_left_by_short_lists_is_filled(self):
        jobs = []
        for i in range(2):
            name, uid = "pt-rrrr%04d" % i, "r%d" % i
            self.sco.workers[name] = [(worker_of(uid, k), "Running") for k in range(3)] + [(worker_of(uid, 3), "Failed")]
            jobs.append(running_job(name, uid, replicas=4))
        jobs += self.add_jobs(("pt-rrrr0010", "r10", 1), ("pt-rrrr0011", "r11", 1))
        self.feed(jobs)
        info = self.sampler.run_round()
        self.assertEqual((info["planned"], info["sampled"], info["skipped"]), (8, 8, 0))
        self.assertEqual(info["worker_lists"], 4)

    def test_a_failed_list_does_not_hold_the_others_back(self):
        big = running_job("pt-rrrr0100", "s0", replicas=8)
        self.sco.workers_error = lambda name: "Error: context deadline exceeded" if name == "pt-rrrr0100" else None
        small = self.add_jobs(("pt-rrrr0101", "s1", 1), ("pt-rrrr0102", "s2", 1), ("pt-rrrr0103", "s3", 1))
        self.feed([big] + small)
        info = self.sampler.run_round()
        self.assertEqual(info["sampled"], 3)
        self.assertEqual(info["errors"], {"workers": 1})

    def test_a_run_listed_before_counts_as_its_running_workers(self):
        self.cfg.update({"gpu": {"max_nodes": 4}})
        jobs = []
        for i in range(2):  # eight nodes each by spec, two of them Running: listed again every round
            name, uid = "pt-rrrr%04d" % (300 + i), "y%d" % i
            self.sco.workers[name] = [(worker_of(uid, k), "Running" if k < 2 else "Pending") for k in range(8)]
            jobs.append(running_job(name, uid, replicas=8))
        self.feed(jobs)
        self.assertEqual(self.sampler.run_round()["planned"], 4)
        self.now[0] += 300
        with mock.patch.object(self.sampler, "_list_many", wraps=self.sampler._list_many) as lm:
            info = self.sampler.run_round()
        self.assertEqual(info["planned"], 4)
        self.assertEqual(lm.call_count, 1)  # both re-listed together, not one after the other

    def test_more_runs_than_room_still_stops_at_max_nodes(self):
        self.feed(self.add_jobs(*[("pt-rrrr%04d" % (200 + i), "t%d" % i, 1) for i in range(12)]))
        info = self.sampler.run_round()
        self.assertEqual((info["planned"], info["worker_lists"]), (8, 8))
        self.assertEqual(len(self.sco.worker_calls), 8)


class TailTests(SamplerTestCase):
    """A run whose list is listed again every round still has all of its workers sampled."""
    gpu_config = {"max_nodes": 4}

    def test_workers_of_a_long_list_take_turns(self):
        name, uid = "pt-tttt0001", "tt"
        self.sco.workers[name] = [(worker_of(uid, k), "Running") for k in range(6)] + [(worker_of(uid, 6), "Pending")]
        self.feed([running_job(name, uid, replicas=7)])
        for _ in range(3):
            self.sampler.run_round()
            self.now[0] += 300
        self.assertEqual({w for _, w in self.sco.exec_calls}, {worker_of(uid, k) for k in range(6)})


class IncompleteRunTurnTests(SamplerTestCase):
    """A run with a worker that is not Running is listed again every round; its Running
    workers still take their turn with everyone else's."""
    gpu_config = {"max_nodes": 8, "interval_seconds": 300}

    def test_a_big_incomplete_run_keeps_every_node_current(self):
        name, uid = "pt-xxxx0001", "xx"
        self.sco.workers[name] = [(worker_of(uid, k), "Running") for k in range(24)] + [(worker_of(uid, 24), "Pending")]
        jobs = [running_job(name, uid, replicas=25)]
        jobs += self.add_jobs(*[("pt-cccc%04d" % i, "cc%d" % i, 8) for i in range(4)])
        self.feed(jobs)
        worst = 24
        for k in range(30):
            self.sampler.run_round()
            self.now[0] += 300
            if k >= 12:
                fresh = [r for r in self.sampler.nodes_view(self.cfg.get(), self.now[0])
                         if r["job"] == name and r["gpus"] and not r["stale"]]
                worst = min(worst, len(fresh))
        self.assertEqual(worst, 24)


class StartupTests(SamplerTestCase):
    """The page or `top` asks for the status before the first collection round."""

    def test_saved_samples_come_back_after_an_early_status(self):
        jobs = self.add_jobs(*[("pt-uuuu%04d" % i, "u%d" % i, 1) for i in range(3)])
        self.feed(jobs)
        self.sampler.run_round()
        self.now[0] += 20
        again = self.make()
        cfg = self.cfg.get()
        early = again.status(cfg, self.now[0])  # no jobs known yet
        self.assertEqual(early["summary"]["nodes"], 0)
        again.update_jobs(cfg, jobs, self.now[0])
        self.assertEqual(again.status(cfg, self.now[0])["summary"]["nodes"], 3)
        self.assertEqual(len([r for r in again.nodes_view(cfg, self.now[0]) if r["gpus"]]), 3)
        self.assertFalse(again._due(cfg, self.now[0]))  # and no extra round right away


class PeriodTests(SamplerTestCase):
    gpu_config = {"max_nodes": 4, "concurrency": 1, "interval_seconds": 300, "timeout_seconds": 300}

    def slow(self, seconds):
        def answer(name, worker):
            self.now[0] += seconds
            return terminal([row(0, "GPU-" + worker[-14:], "70", used="40000")])
        return answer

    def test_status_reports_the_period(self):
        self.sco.answer = self.slow(200)
        self.feed(self.add_jobs(("pt-vvvv0001", "v1", 1), ("pt-vvvv0002", "v2", 1)))
        info = self.sampler.run_round()
        st = self.sampler.status(self.cfg.get(), info["finished_at"])
        self.assertEqual(st["period_seconds"], 400 + 150)
        self.assertEqual(info["length_s"], 400)

    def test_a_round_cut_short_keeps_the_last_full_length(self):
        self.sco.answer = self.slow(200)
        jobs = self.add_jobs(("pt-vvvv0001", "v1", 1), ("pt-vvvv0002", "v2", 1))
        self.feed(jobs)
        self.sampler.run_round()
        span = self.sampler.status(self.cfg.get(), self.now[0])["fresh_seconds"]
        self.now[0] += 600
        self.sco.answer = lambda n, w: '{"level":"error","message":"Error: 401 Unauthorized"}\r\n'
        info = self.sampler.run_round()
        self.assertEqual(info["aborted"], "auth")
        self.assertEqual((info["duration_s"], info["length_s"]), (0, 400))
        st = self.sampler.status(self.cfg.get(), self.now[0])
        self.assertEqual((st["period_seconds"], st["fresh_seconds"]), (550, span))
        # The short round itself is not followed by a pause.
        self.assertEqual(st["next_round_at"], info["started_at"] + 300)

    def test_a_round_where_every_node_failed_keeps_the_last_full_length(self):
        self.sco.answer = self.slow(200)
        self.feed(self.add_jobs(("pt-vvvv0001", "v1", 1), ("pt-vvvv0002", "v2", 1)))
        self.sampler.run_round()
        span = self.sampler.status(self.cfg.get(), self.now[0])["fresh_seconds"]
        self.now[0] += 600
        # The network is down: each exec fails at once, without stopping the round.
        self.sco.answer = lambda n, w: (_ for _ in ()).throw(ScoError("login", "connection refused"))
        info = self.sampler.run_round()
        self.assertIsNone(info["aborted"])
        self.assertEqual((info["failed"], info["duration_s"], info["length_s"]), (2, 0, 400))
        self.assertEqual(self.sampler.status(self.cfg.get(), self.now[0])["fresh_seconds"], span)

    def test_no_pause_after_a_round_the_computer_slept_through(self):
        self.sco.answer = self.slow(0)
        mono = [0.0]
        self.sampler = GpuSampler(self.cfg, self.store, self.sco, clock=lambda: self.now[0], supported=True,
                                  monotonic=lambda: mono[0])
        self.feed(self.add_jobs(("pt-vvvv0001", "v1", 1)))

        def sleepy(name, worker):
            self.now[0] += 3600  # asleep: the wall clock moves, the monotonic one does not
            return terminal([row(0, "GPU-" + worker[-14:], "70", used="40000")])

        self.sco.answer = sleepy
        info = self.sampler.run_round()
        self.assertEqual(info["finished_at"] - info["started_at"], 3600)
        self.assertTrue(self.sampler._due(self.cfg.get(), info["finished_at"]))


class HostIdTests(unittest.TestCase):
    def test_marks_store_a_digest_not_the_host_name(self):
        import socket
        name = socket.gethostname()
        if not name:
            self.skipTest("no host name")
        self.assertEqual(len(gpu._HOST), 16)
        self.assertNotIn(name.lower(), gpu._HOST.lower())
        self.assertEqual(gpu._HOST, gpu._host_id())


class SummaryTests(unittest.TestCase):
    def test_summarize_and_downsample(self):
        nodes = [{"sampled_at": NOW, "gpus": [{"util": 10.0, "mem_pct": 20.0, "mem_util": 5.0, "power_w": 100.0,
                                               "temp_c": 40, "name": "H100 80GB HBM3", "low": False,
                                               "maybe_idle": False},
                                              {"util": 2.0, "mem_pct": 1.0, "mem_util": 0.0, "power_w": 70.0,
                                               "temp_c": 30, "name": "H100 80GB HBM3", "maybe_idle": True}]}]
        s = gpu.summarize(nodes)
        self.assertEqual((s["gpus"], s["nodes"], s["avg_util"], s["low_gpus"], s["idle_gpus"]), (2, 1, 6.0, 1, 1))
        self.assertEqual(s["models"], [{"name": "H100 80GB HBM3", "gpus": 2}])
        pts = [{"t": NOW + i, "util": float(i % 2) * 100, "mem_pct": 50.0, "mem_util": 1.0, "gpus": 2, "nodes": 1,
                "low": 0, "idle": 0} for i in range(1200)]
        out = gpu.downsample(pts, 600)
        self.assertEqual(len(out), 600)
        self.assertEqual(out[0]["util"], 50.0)
        self.assertEqual(gpu.short_name("NVIDIA A100-SXM4-80GB"), "A100-SXM4-80GB")


if __name__ == "__main__":
    unittest.main()
