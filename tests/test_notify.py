import os
import unittest
from unittest import mock

import _util  # noqa: F401

from scpanel import notify
from scpanel.notify import Notifier, applescript_string, osascript_command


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
            self.assertEqual(Notifier(platform="win32").method(), "none")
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


if __name__ == "__main__":
    unittest.main()
