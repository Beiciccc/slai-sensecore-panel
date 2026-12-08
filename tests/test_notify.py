import base64
import os
import re
import time
import unittest
from unittest import mock
from xml.dom import minidom

import _util  # noqa: F401

from scpanel import notify
from scpanel.notify import Notifier, applescript_string, osascript_command

PS = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"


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
                for _ in range(50):
                    if run.called:
                        break
                    import time
                    time.sleep(0.02)
                args, kwargs = run.call_args
                self.assertEqual(args[0][0], "osascript")
                self.assertNotIn("shell", kwargs)
                self.assertNotIn("creationflags", kwargs)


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


if __name__ == "__main__":
    unittest.main()
