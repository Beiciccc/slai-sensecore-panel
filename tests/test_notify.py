import base64
import json
import os
import random
import re
import threading
import time
import unittest
from collections import Counter
from unittest import mock
from xml.dom import minidom

from _util import NOW

from scpanel import analytics, notify
from scpanel.notify import (Digest, Notifier, about_run, about_wait, applescript_string, news_of, osascript_command,
                            round_of)
from scpanel.projects import Grouper
from scpanel.store import Run

PS = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
ME, YOU = "L900000001", "L900000002"
A, B = "gpu-cluster-a", "gpu-cluster-b"
HOUR = 3600.0


def wait_called(m):
    for _ in range(100):
        if m.called:
            return
        time.sleep(0.02)


class NotifyTests(unittest.TestCase):
    def test_applescript_escaping(self):
        self.assertEqual(applescript_string('say "hi" \\ end'), '"say \\"hi\\" \\\\ end"')
        self.assertEqual(applescript_string("a\nb\tc"), '"a b c"')

    def test_osascript_command_is_argument_list(self):
        cmd = osascript_command('t"1', "body")
        self.assertEqual(cmd[:2], ["osascript", "-e"])
        self.assertEqual(len(cmd), 3)
        self.assertIn('with title "t\\"1"', cmd[2])
        self.assertIn('subtitle "SLAI 算力面板"', cmd[2])
        self.assertTrue(cmd[2].startswith('display notification "body"'))

    def test_native_shell_disables_python_notifications(self):
        with mock.patch.dict(os.environ, {"SCPANEL_NATIVE_NOTIFY": "1"}):
            n = Notifier(platform="darwin")
            self.assertEqual(n.method(), "native-shell")
            with mock.patch("subprocess.run") as run:
                self.assertFalse(n.send("t", "b"))
                run.assert_not_called()

    def test_platforms(self):
        with mock.patch.dict(os.environ, {"SCPANEL_NATIVE_NOTIFY": ""}):
            self.assertEqual(Notifier(platform="darwin").method(), "osascript")
            with mock.patch.object(notify, "powershell_path", return_value=None):
                self.assertEqual(Notifier(platform="win32").method(), "none")
            with mock.patch.object(notify, "powershell_path", return_value=PS):
                self.assertEqual(Notifier(platform="win32").method(), "powershell-toast")
            with mock.patch.object(notify.shutil, "which", return_value=None):
                self.assertEqual(Notifier(platform="linux").method(), "none")
            with mock.patch.object(notify.shutil, "which", return_value="/usr/bin/notify-send"):
                n = Notifier(platform="linux")
                self.assertEqual(n.method(), "notify-send")
                self.assertEqual(n.command("t", "b")[0], "notify-send")

    def test_send_runs_without_shell(self):
        with mock.patch.dict(os.environ, {"SCPANEL_NATIVE_NOTIFY": ""}):
            n = Notifier(platform="darwin")
            with mock.patch("subprocess.run") as run:
                self.assertTrue(n.send("title", "body"))
                wait_called(run)
                args, kwargs = run.call_args
                self.assertEqual(args[0][0], "osascript")
                self.assertNotIn("shell", kwargs)
                self.assertNotIn("creationflags", kwargs)

    def test_before_the_program_ends(self):
        """What was sent is shown first, but nobody waits for ever."""
        go = threading.Event()
        with mock.patch.dict(os.environ, {"SCPANEL_NATIVE_NOTIFY": ""}), \
                mock.patch("subprocess.run", side_effect=lambda *a, **kw: go.wait(5)):
            n = Notifier(platform="darwin")
            n.flush()  # nothing was sent
            n.send("title", "body")
            n.flush(timeout=.01)
            self.assertTrue(n._senders[0].is_alive())
            go.set()
            n.flush()
            self.assertFalse(n._senders[0].is_alive())


def decoded_toast(script):
    """The toast XML carried inside a PowerShell script."""
    m = re.search(r"FromBase64String\('([^']*)'\)", script)
    return base64.b64decode(m.group(1)).decode("utf-8")


class WindowsToastTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"SCPANEL_NATIVE_NOTIFY": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_command_shape(self):
        with mock.patch.object(notify, "powershell_path", return_value=PS):
            cmd = Notifier(platform="win32").command("任务开始运行", "exp-1（pt-abc）")
        self.assertEqual(cmd[:7], [PS, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                                   "-Command", cmd[6]])
        self.assertEqual(len(cmd), 7)
        script = cmd[6]
        self.assertIn("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                      "ContentType = WindowsRuntime]", script)
        self.assertIn("CreateToastNotifier('%s')" % notify.POWERSHELL_APP_ID, script)
        self.assertEqual(notify.POWERSHELL_APP_ID,
                         "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe")
        # One line, no double quotes: nothing for the Windows command line to re-quote.
        self.assertNotIn('"', script)
        self.assertNotIn("\n", script)
        doc = minidom.parseString(decoded_toast(script).encode("utf-8"))
        texts = [t.firstChild.data for t in doc.getElementsByTagName("text")]
        self.assertEqual(texts, ["任务开始运行", "exp-1（pt-abc）", "SLAI 算力面板"])
        self.assertEqual(doc.getElementsByTagName("binding")[0].getAttribute("template"), "ToastGeneric")

    def test_text_cannot_escape_xml_or_powershell(self):
        title = "a</text><text>x & y \"q\" 'z' <b>"
        body = "'); Remove-Item C:\\ -Recurse; ('$(calc)`n\u0007\nnext\ud800\uffff"
        script = notify.toast_script(title, body)
        # Only base64 characters inside the one string literal built from the text.
        literals = re.findall(r"'([^']*)'", script)
        payload = re.search(r"FromBase64String\('([^']*)'\)", script).group(1)
        self.assertRegex(payload, r"^[A-Za-z0-9+/=]+$")
        self.assertEqual(set(literals), {"Stop", payload, notify.POWERSHELL_APP_ID})
        for needle in ("Remove-Item", "calc", "</text>", "&"):
            self.assertNotIn(needle, script.replace(payload, ""))
        xml = decoded_toast(script)
        doc = minidom.parseString(xml.encode("utf-8"))
        texts = [t.firstChild.data for t in doc.getElementsByTagName("text")]
        self.assertEqual(len(texts), 3)
        self.assertEqual(texts[0], title)
        self.assertIn("Remove-Item", texts[1])
        self.assertNotIn("\n", texts[1])
        self.assertNotIn("\u0007", texts[1])
        self.assertIn("&lt;/text&gt;", xml)
        self.assertIn("&amp;", xml)
        self.assertIn("&quot;", xml)
        self.assertIn("&apos;", xml)

    def test_long_text_is_cut(self):
        xml = notify.toast_xml("t" * 500, "b" * 1000)
        doc = minidom.parseString(xml.encode("utf-8"))
        texts = [t.firstChild.data for t in doc.getElementsByTagName("text")]
        self.assertEqual(len(texts[0]), 120)
        self.assertEqual(len(texts[1]), 240)
        self.assertTrue(texts[1].endswith("…"))

    def test_send_hides_the_console_window(self):
        with mock.patch.object(notify, "powershell_path", return_value=PS), \
                mock.patch("subprocess.run") as run:
            self.assertTrue(Notifier(platform="win32").send("t", "b"))
            wait_called(run)
        args, kwargs = run.call_args
        self.assertEqual(args[0][0], PS)
        self.assertEqual(kwargs["creationflags"], 0x08000000)
        self.assertEqual(notify.CREATE_NO_WINDOW, 0x08000000)
        self.assertNotIn("shell", kwargs)

    def test_no_powershell_means_no_notification(self):
        with mock.patch.object(notify, "powershell_path", return_value=None), \
                mock.patch("subprocess.run") as run:
            n = Notifier(platform="win32")
            self.assertEqual(n.method(), "none")
            self.assertIsNone(n.command("t", "b"))
            self.assertFalse(n.send("t", "b"))
        run.assert_not_called()

    def test_native_shell_still_wins(self):
        with mock.patch.dict(os.environ, {"SCPANEL_NATIVE_NOTIFY": "1"}), \
                mock.patch.object(notify, "powershell_path", return_value=PS):
            self.assertEqual(Notifier(platform="win32").method(), "native-shell")

    def test_powershell_path(self):
        root = "C:\\Windows"
        with mock.patch.object(notify.os.path, "isfile", side_effect=lambda p: p == PS), \
                mock.patch.object(notify.shutil, "which", return_value=None) as which:
            self.assertEqual(notify.powershell_path({"SystemRoot": root}), PS)
            self.assertEqual(notify.powershell_path({"SYSTEMROOT": root}), PS)
            self.assertEqual(notify.powershell_path({"windir": root}), PS)
            which.assert_not_called()
            self.assertIsNone(notify.powershell_path({}))
            which.assert_called_once_with("powershell.exe")
        with mock.patch.object(notify.os.path, "isfile", return_value=False), \
                mock.patch.object(notify.shutil, "which", return_value="D:\\ps\\powershell.exe"):
            self.assertEqual(notify.powershell_path({"SystemRoot": root}), "D:\\ps\\powershell.exe")


def job(**more):
    """A run as the snapshot has it: asked for at NOW - 3 h, with half an hour of waiting."""
    j = {"name": "pt-demo0001", "display_name": "agent-7", "cluster": B, "quota": "SPOT", "gpus": 1,
         "phase": "running", "maybe_preempted": False, "created": NOW - 3 * HOUR, "started": NOW - 2.5 * HOUR,
         "completed": None, "wait_s": 1800.0, "run_s": 2.5 * HOUR}
    return dict(j, **more)


class TextTests(unittest.TestCase):
    def test_a_run_that_begins(self):
        self.assertEqual(about_run(job(gpus=2), "job_running"), ("任务开跑", "agent-7 在集群 B 开跑，用 2 张闲时卡，等了 30 分钟"))
        self.assertEqual(about_run(job(quota="RESERVED", wait_s=20.0), "job_running")[1],
                         "agent-7 在集群 B 开跑，用 1 张标准卡，等了不到 1 分钟")
        # Slices of a card are no cards, and a run without a name of its own goes by that of the platform.
        sliced = job(gpus=0, mig=2, display_name="", wait_s=None, cluster="debug-mig-cluster-a")
        self.assertEqual(about_run(sliced, "job_running")[1], "pt-demo0001 在调试 MIG A 开跑")

    def test_a_run_that_ends(self):
        for kind, more, title, tail in (
                ("job_finished", {"phase": "succeeded"}, "任务跑完", ""),
                ("job_stopped", {"phase": "stopped"}, "任务停掉了", ""),
                ("job_stopped", {"phase": "deleted"}, "任务已删除", ""),
                ("job_failed", {"phase": "failed"}, "任务失败", ""),
                ("job_failed", {"phase": "failed", "maybe_preempted": True}, "闲时任务被收回",
                 "。平台不说原因，程序自己出错也会这样")):
            self.assertEqual(about_run(job(**more), kind), (title, "agent-7 在集群 B 跑了 2.5 小时" + tail), kind)

    def test_a_run_that_never_began(self):
        never = job(phase="failed", started=None, completed=NOW, run_s=None, wait_s=None)
        self.assertEqual(about_run(never, "job_failed"), ("任务失败", "agent-7 在集群 B 还没开跑，等了 3 小时"))
        self.assertEqual(about_run(dict(never, created=None), "job_failed")[1], "agent-7 在集群 B 还没开跑")

    def test_a_request_that_waits_for_long(self):
        late = job(phase="queued", started=None, wait_s=7230.0, cluster=A)
        self.assertEqual(about_wait(late, {"p50": 78.0}), ("请求等得太久",
                         "agent-7 等了 2 小时，到了我设的提醒时间。集群 A 要 1 张的请求一般等 1.3 小时"))
        self.assertEqual(about_wait(dict(late, gpus=0, mig=1), {"p50": .4})[1],
                         "agent-7 等了 2 小时，到了我设的提醒时间。集群 A 这样的请求一般等不到 1 分钟")
        for unknown in (None, {"p50": None}):
            self.assertEqual(about_wait(late, unknown)[1], "agent-7 在集群 A 等了 2 小时，到了我设的提醒时间")


class DigestTests(unittest.TestCase):
    """A small world: runs of mine and of others that end, and the rounds in which the panel sees it."""

    def setUp(self):
        self.now, self.runs, self.seen, self.poll, self.way = NOW, {}, set(), 30, "each"
        self.digest = Digest()
        self.grouper = Grouper([{"id": "agent", "name": "Agent RL", "prefixes": ["agent"]},
                                {"id": "rm", "name": "奖励模型", "prefixes": ["rm"]},
                                {"id": "eval", "name": "评测", "prefixes": ["eval"]}])

    def begin(self, *names, user=ME, cluster=B, gpus=1, hours=5.0):
        for name in names:
            started = self.now - hours * HOUR
            self.runs[name] = Run(name + ":u", "pt-" + name, "u", name, user, cluster, cluster, "SPOT", gpus, 0, 1,
                                  started - 600, started, None, "running")

    def end(self, *names, phase="failed", ago=5.0):
        for name in names:
            self.runs[name] = self.runs[name]._replace(ended=self.now - ago, phase=phase)

    def ask_again(self, *names):
        """The same names in the queue once more, beside the runs that ended."""
        for name in names:
            self.runs[name + "/2"] = self.runs[name]._replace(key=name + ":u2", name="pt-%s-2" % name, created=self.now,
                                                              started=None, ended=None, phase="queued")

    def view(self, known=None, readable=True):
        cfg = {"user_name": ME, "poll_seconds": self.poll, "notify": {"digest": self.way}}
        runs = list(self.runs.values()) if readable and self.digest.runs_since(self.now) is not None else ()
        return round_of(self.now, self.now if known is None else known, cfg, runs, self.grouper)

    def round(self, seconds=0, **kw):
        """The next round, ``seconds`` later: what ended is noticed, and what is due is told."""
        self.now += seconds
        for run in self.runs.values():
            if run.user == ME and run.ended is not None and run.key not in self.seen:
                self.seen.add(run.key)
                j = job(name=run.name, display_name=run.display_name, cluster=run.cluster, gpus=run.gpus,
                        phase=run.phase, started=run.started, completed=run.ended, run_s=run.ended - run.started,
                        maybe_preempted=analytics.reclaimed(run))
                kind = {"failed": "job_failed", "succeeded": "job_finished"}[run.phase]
                self.digest.add(news_of(j, self.now, kind, *about_run(j, kind)))
        return self.digest.due(self.view(**kw))

    def rounds(self, seconds, **kw):
        out = []
        for _ in range(int(seconds / self.poll)):
            out += self.round(self.poll, **kw)
        return out

    def titles(self, seconds):
        return [title for title, _, _ in self.rounds(seconds)]

    def test_what_is_no_loss_is_told_at_once(self):
        self.begin("agent-1", "agent-2")
        self.end("agent-1", "agent-2", phase="succeeded")
        self.assertEqual(self.round(), [("任务跑完", "agent-%d 在集群 B 跑了 5 小时" % n, "pt-agent-%d" % n) for n in (1, 2)])
        self.assertIsNone(self.digest.runs_since(self.now))  # nobody needs to read thousands of runs for that
        self.assertEqual(self.rounds(3600), [])

    def test_a_loss_that_comes_alone(self):
        self.begin("agent-1", "agent-2")
        self.end("agent-1")
        self.assertEqual(self.round() + self.rounds(270), [])
        self.assertEqual(self.rounds(60), [("闲时任务被收回", "agent-1 在集群 B 跑了 5 小时。平台不说原因，程序自己出错也会这样", "pt-agent-1")])
        self.assertEqual(self.rounds(7200), [])

    def test_a_wave_is_one_message(self):
        self.begin(*["agent-%d" % i for i in range(4)])
        self.begin("rm-1", gpus=8)
        self.begin("eval-1", "eval-2")
        self.begin("theirs", user=YOU, gpus=16)
        self.end("agent-0", "agent-1", "rm-1", "theirs")
        self.assertEqual(self.round(), [])
        self.end("agent-2", "eval-1")
        self.assertEqual(self.round(30) + self.rounds(90), [])
        self.assertEqual(self.rounds(30), [(
            "集群 B 已经收回我的 12 张",
            "到现在为止，别人的也收回了 16 张。我的是奖励模型 8 张、Agent RL 3 张、评测 1 张", None)])
        # All but one are asked for again.
        self.begin("agent-0", "agent-1", "agent-2", "rm-1", hours=0)
        self.assertEqual(self.titles(400), [])
        self.assertEqual(self.rounds(3600), [("eval-1 没有再排队", "集群 B 的回收潮 10 分钟前结束。它跑了 5 小时", "pt-eval-1")])

    def test_who_was_hit(self):
        self.begin("agent-1")
        self.begin("theirs", user=YOU, gpus=7)
        self.end("agent-1", "theirs")
        told = self.round() + self.rounds(400)
        self.assertEqual(told, [("集群 B 已经收回我的 1 张", "到现在为止，别人的也收回了 7 张。我的是 agent-1，跑了 5 小时", "pt-agent-1")])
        self.setUp()
        self.begin(*["rm-%d" % i for i in range(6)])
        self.poll = 600  # by the first round after it the wave is over
        self.end(*["rm-%d" % i for i in range(6)])
        self.assertEqual(self.round() + self.rounds(600),
                         [("集群 B 收回我的 6 张", "没有收回别人的。我的都是奖励模型的", None)])
        self.assertEqual(self.titles(600), ["6 个被收回的任务没有再排队"])  # not in the same round
        self.setUp()
        self.begin("agent-1", "rm-1", "eval-1", "其他-1", "agent-2")
        self.end("agent-1", "rm-1", "eval-1", "其他-1", "agent-2")
        self.assertEqual((self.round() + self.rounds(200))[0][1],
                         "到现在为止，没有收回别人的。我的是 Agent RL 2 张、评测 1 张、其他 1 张等")

    def test_a_wave_that_goes_on(self):
        self.begin(*["agent-%d" % i for i in range(40)])
        told = []
        for i in range(40):  # one every two minutes
            self.end("agent-%d" % i)
            told += self.round() + self.rounds(90)
            self.now += 30
        # Five make a wave, and an hour later it is told again.
        self.assertEqual([title for title, _, _ in told], ["集群 B 已经收回我的 5 张", "集群 B 已经收回我的 38 张"])
        self.assertEqual(self.rounds(1200), [("40 个被收回的任务没有再排队",
                         "集群 B 的回收潮 10 分钟前结束，一共收回我的 40 张。agent-39 跑了 6.3 小时，agent-38 跑了 6.3 小时，还有 38 个", None)])

    def test_a_wave_that_begins_slowly(self):
        """The first loss does not wait for ever for a wave to come of it."""
        self.begin(*["agent-%d" % i for i in range(6)])
        told = []
        for i in range(6):
            self.end("agent-%d" % i)
            told += self.titles(240) if i else [title for title, _, _ in self.round() + self.rounds(210)]
        self.assertEqual(told, ["闲时任务被收回"] * 2 + ["集群 B 已经收回我的 5 张"])

    def test_a_second_burst(self):
        """It goes on with the wave that was told, until both together are longer than half an hour."""
        self.begin(*["agent-%d" % i for i in range(9)])
        self.begin(*["theirs-%d" % i for i in range(7)], user=YOU)
        self.end(*["agent-%d" % i for i in range(5)])
        self.assertEqual([title for title, _, _ in self.round() + self.rounds(510)], ["集群 B 已经收回我的 5 张"])
        self.end(*["agent-%d" % i for i in range(5, 9)])
        self.end("theirs-0")
        told = self.round(30)
        for i in range(1, 7):  # of the others one every four minutes
            told += self.rounds(240)
            self.end("theirs-%d" % i)
        self.assertEqual(told, [])
        self.assertEqual(self.round(30), [
            ("集群 B 已经收回我的 4 张", "到现在为止，别人的也收回了 7 张。我的都是 Agent RL 的", None)])

    def test_the_clock_of_the_platform_is_slow(self):
        """What it says has ended long ago is news here, and others may follow."""
        self.begin("agent-1")
        self.end("agent-1", ago=400)
        self.assertEqual(self.round() + self.rounds(210), [])
        self.assertEqual([title for title, _, _ in self.rounds(60)], ["闲时任务被收回"])

    def test_not_asked_for_again_is_told_only_while_it_is_news(self):
        for asleep in (.6, 5):
            self.setUp()
            self.begin(*["agent-%d" % i for i in range(6)])
            self.end(*["agent-%d" % i for i in range(6)])
            self.assertEqual(len(self.round() + self.rounds(240)), 1)
            self.now += asleep * HOUR
            self.assertEqual(self.rounds(1200), [])

    def test_ten_minutes_in_one_message(self):
        self.way = "10min"
        self.begin("agent-1", "agent-2", "agent-3", "rm-1", "rm-2")
        self.end("agent-1", phase="succeeded")
        self.assertEqual(self.round() + self.rounds(300), [])
        self.end("agent-2", phase="succeeded")
        self.runs["rm-1"] = self.runs["rm-1"]._replace(quota="RESERVED")
        self.end("rm-1")
        self.assertEqual(self.rounds(270), [])
        self.assertEqual(self.rounds(30), [("10 分钟里 3 件事", "2 个跑完，1 个失败。失败的是 rm-1", None)])
        # The next thing that happens opens the next window. What is the only one in it speaks for itself.
        self.assertEqual(self.rounds(1800), [])
        self.end("agent-3", phase="succeeded")
        self.assertEqual(self.round() + self.rounds(570), [])
        self.assertEqual(self.rounds(30), [("任务跑完", "agent-3 在集群 B 跑了 5.7 小时", "pt-agent-3")])

    def test_a_loss_at_the_end_of_a_window(self):
        """It is told with the window in which it was noticed, which waits until it is clear what kind of loss it is."""
        self.way = "10min"
        self.begin("agent-1", "agent-2")
        self.end("agent-1", phase="succeeded")
        self.assertEqual(self.round() + self.rounds(540), [])
        self.end("agent-2")
        self.assertEqual(self.round() + self.rounds(270), [])
        self.assertEqual(self.rounds(60), [("10 分钟里 2 件事", "1 个跑完，1 个被收回", None)])

    def test_a_wave_does_not_wait_for_the_window(self):
        self.way = "10min"
        self.begin(*["agent-%d" % i for i in range(6)])
        self.end("agent-5", phase="succeeded")
        self.end(*["agent-%d" % i for i in range(5)])
        self.assertEqual(self.round() + self.rounds(120)[:1], [
            ("集群 B 已经收回我的 5 张", "到现在为止，没有收回别人的。我的都是 Agent RL 的", None)])
        self.assertEqual(self.titles(480), ["任务跑完", "5 个被收回的任务没有再排队"])

    def test_only_waves(self):
        self.way = "waves"
        self.begin(*["agent-%d" % i for i in range(8)])
        self.end("agent-6", phase="succeeded")
        self.end("agent-7")
        self.assertEqual(self.round() + self.rounds(1200), [])
        self.end(*["agent-%d" % i for i in range(6)])
        self.assertEqual(self.titles(1200), ["集群 B 已经收回我的 6 张", "6 个被收回的任务没有再排队"])

    def test_what_failed_by_itself_is_told_in_every_way(self):
        """Whoever wants to hear of waves only still has to know that a program of theirs broke."""
        self.way = "waves"
        self.begin("agent-1", "agent-2", "rm-1", "rm-2")
        for name in ("rm-1", "rm-2"):
            self.runs[name] = self.runs[name]._replace(quota="RESERVED")  # nobody takes a standard card back
        self.end("rm-1")
        self.end("agent-1", phase="succeeded")
        self.end("agent-2")
        self.assertEqual(self.round() + self.rounds(1200), [("任务失败", "rm-1 在集群 B 跑了 5 小时", "pt-rm-1")])
        self.end("rm-2")
        self.assertEqual(self.round(30), [("任务失败", "rm-2 在集群 B 跑了 5.3 小时", "pt-rm-2")])
        # Also when it is the last thing the panel hears of.
        self.begin("rm-3", "agent-3")
        self.runs["rm-3"] = self.runs["rm-3"]._replace(quota="RESERVED")
        self.end("rm-3")
        self.end("agent-3", phase="succeeded")
        self.now += 5
        self.digest.add(news_of(job(display_name="rm-3", quota="RESERVED", phase="failed"), self.now, "job_failed",
                                "任务失败", "rm-3"))
        self.digest.add(news_of(job(phase="succeeded"), self.now, "job_finished", "任务跑完", "agent-3"))
        self.assertEqual(self.digest.close(self.view()), [("任务失败", "rm-3", "pt-demo0001")])

    def test_what_a_wave_took_in_the_end(self):
        """The message about it goes out while it goes on; what it takes after that must not be lost."""
        def wave(first, then, again=True):
            self.setUp()
            names = ["agent-%d" % i for i in range(first + then)]
            self.begin(*names)
            self.begin("theirs", user=YOU, gpus=3)
            self.end(*(names[:first] + ["theirs"]))
            told = self.round() + self.rounds(210)
            self.end(*names[first:])
            told += self.round(30)
            if again:
                self.ask_again(*names)
            return [title for title, _, _ in told], self.rounds(1800)
        title = "集群 B 的回收潮结束，一共收回我的 %d 张"
        self.assertEqual(wave(7, 8), (["集群 B 已经收回我的 7 张"], [(title % 15, "别人的也收回了 3 张。我的都是 Agent RL 的", None)]))
        self.assertEqual(wave(4, 1)[1][0][0], title % 5)   # a quarter more
        self.assertEqual(wave(20, 3)[1][0][0], title % 23)
        for few in ((20, 2), (7, 0)):
            self.assertEqual(wave(*few)[1], [], few)
        # Where the names are told, the number goes with them.
        told = wave(7, 8, again=False)[1]
        self.assertEqual([title for title, _, _ in told], ["15 个被收回的任务没有再排队"])
        self.assertIn("一共收回我的 15 张", told[0][1])

    def test_the_panel_is_closed_during_a_wave(self):
        """What it says at the end is what it knew then. The next one tells the rest when the wave is over."""
        names = ["agent-%d" % i for i in range(15)]
        self.begin(*names)
        self.end(*names[:5])
        self.assertEqual(self.round() + self.rounds(30), [])
        self.assertEqual([title for title, _, _ in self.digest.close(self.view())], ["集群 B 已经收回我的 5 张"])
        self.digest = Digest(json.loads(json.dumps(self.digest.told)))
        self.end(*names[5:])
        self.assertEqual(self.round(60), [])
        self.ask_again(*names)
        self.assertEqual(self.titles(1800), ["集群 B 的回收潮结束，一共收回我的 15 张"])

    def test_the_setting_is_changed(self):
        self.way = "10min"
        self.begin("agent-1", "agent-2")
        self.end("agent-1", "agent-2", phase="succeeded")
        self.assertEqual(self.round() + self.rounds(120), [])
        self.way = "waves"
        self.assertEqual(self.round(30), [("2 分钟里 2 件事", "2 个跑完", None)])
        self.assertEqual(self.rounds(1200), [])

    def test_when_the_panel_is_closed(self):
        self.begin(*["agent-%d" % i for i in range(5)])
        self.begin("rm-1", cluster=A)
        self.way = "10min"
        self.end("rm-1", *["agent-%d" % i for i in range(5)])
        self.begin("eval-1")
        self.end("eval-1", phase="succeeded")
        self.assertEqual(self.round() + self.rounds(60), [])
        want = [("集群 B 已经收回我的 5 张", "到现在为止，没有收回别人的。我的都是 Agent RL 的", None),
                ("1 分钟里 2 件事", "1 个跑完，1 个被收回", None)]
        self.assertEqual(self.digest.open(self.view()), want)
        self.assertEqual(self.digest.told, [])
        self.assertEqual(self.digest.close(self.view()), want)
        self.assertEqual((self.digest.news, self.digest.losses, len(self.digest.told)), ([], [], 1))
        self.assertEqual(self.digest.open(self.view()), [])
        # Who asked for waves only is not told the rest at the end either.
        self.setUp()
        self.way = "waves"
        self.begin("rm-1")
        self.end("rm-1")
        self.round()
        self.assertEqual(self.digest.close(self.view()), [])

    def test_what_was_told_is_known_after_a_restart(self):
        self.begin(*["agent-%d" % i for i in range(7)])
        self.end(*["agent-%d" % i for i in range(5)])
        self.assertEqual(len(self.round() + self.rounds(150)), 1)
        self.digest = Digest(json.loads(json.dumps(self.digest.told)))
        self.end("agent-5")
        self.assertEqual(self.titles(1200), ["6 个被收回的任务没有再排队"])
        # The same from another copy of the panel, which may have been the first with the message or with the news.
        other = Digest()
        other.learn(self.digest.told)
        self.assertEqual(other.told, self.digest.told)
        other.told[0]["followed"] = False
        self.digest.learn(other.told)
        self.assertTrue(self.digest.told[0]["followed"])
        # What the other one said last counts.
        other.told[0].update(sent=self.digest.told[0]["sent"] + 60, gpus=9)
        self.digest.learn(other.told)
        self.assertEqual(self.digest.told[0]["gpus"], 9)

    def test_without_the_runs_of_others(self):
        """The database cannot be read: each loss is told by itself, five minutes later."""
        self.begin(*["agent-%d" % i for i in range(5)])
        self.end(*["agent-%d" % i for i in range(5)])
        self.assertEqual([title for title, _, _ in self.round() + self.rounds(330, readable=False)], ["闲时任务被收回"] * 5)

    def test_while_the_list_of_jobs_is_old(self):
        """Nobody knows whether more was taken back. Ten minutes are long enough to wait for that."""
        self.begin("agent-1")
        self.end("agent-1")
        self.round()
        known = self.now
        self.assertEqual(self.rounds(570, known=known), [])
        self.assertEqual([title for title, _, _ in self.rounds(30, known=known)], ["闲时任务被收回"])

    def test_every_loss_is_told_once(self):
        """Losses near each other and far apart: a message for every wave, and one for every other loss."""
        rnd = random.Random(5)
        for poll in (15, 30, 120, 600):
            self.setUp()
            self.poll, ends = poll, []
            t = NOW + HOUR
            for n in range(160):
                if n % 4 == 0:  # up to four that belong together, now and then the next four as well
                    t, cluster = t + rnd.choice((320, 580, 640, 1500, 6000, 12000)), rnd.choice((A, B))
                t += rnd.choice((5, 20, 100, 180))
                ends.append((t, "run-%d" % n, rnd.choice((ME, ME, YOU)), cluster, rnd.choice((1, 1, 1, 2, 6))))
            told = []
            for t, name, user, cluster, gpus in ends:
                self.begin(name, user=user, cluster=cluster, gpus=gpus, hours=30)
            while self.now < t + 2 * HOUR:
                self.now += poll
                while ends and ends[0][0] <= self.now:
                    end, name = ends.pop(0)[:2]
                    self.runs[name] = self.runs[name]._replace(ended=end, phase="failed")
                told += self.round()
            runs = list(self.runs.values())
            waves = [w for w in analytics.waves(runs, self.now, NOW, me=ME) if w["mine_jobs"]]
            alone = [r for r in runs if r.user == ME and not any(
                w["cluster"] == r.cluster and w["t"] <= r.ended <= w["t_end"] for w in waves)]
            messages = Counter("wave" if "收回我的" in title else title for title, _, _ in told if "再排队" not in title)
            self.assertGreater(min(len(waves), len(alone)), 3)
            self.assertEqual(messages["闲时任务被收回"], len(alone), poll)
            long = sum(int((w["t_end"] - w["t"]) / 3600) for w in waves)  # told again after an hour
            self.assertTrue(len(waves) <= messages["wave"] <= len(waves) + long, (poll, messages, len(waves), long))


if __name__ == "__main__":
    unittest.main()
