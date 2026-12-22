"""Linux desktop pieces: the AppIndicator tray (with a fake PyGObject), notifications and the
packaging scripts (install.sh with a fake home directory, build.sh, the release archive), plus
the Windows packaging details that can be checked anywhere (file version numbers, installer
settings)."""

import argparse
import ast
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import _util  # noqa: F401

from scpanel import __version__
from scpanel.desktop import core, linux
from scpanel.desktop.core import APP_NAME, SEPARATOR, MenuItem

ICONS = os.path.join(_util.ROOT, "scpanel", "desktop", "icons")
LINUX_PACKAGING = os.path.join(_util.ROOT, "packaging", "linux")
INSTALL_SH = os.path.join(LINUX_PACKAGING, "install.sh")
BUILD_SH = os.path.join(LINUX_PACKAGING, "build.sh")
PACK_PY = os.path.join(LINUX_PACKAGING, "pack.py")
WINDOWS_PACKAGING = os.path.join(_util.ROOT, "packaging", "windows")


def wait_for(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# ------------------------------------------------------------------ fake PyGObject

class FakeWidget:
    def __init__(self, label=""):
        self.label = label
        self.sensitive = True
        self.handlers = []
        self.destroyed = False

    def set_label(self, text):
        self.label = text

    def get_label(self):
        return self.label

    def set_sensitive(self, value):
        self.sensitive = bool(value)

    def connect(self, signal, callback, *data):
        self.handlers.append((signal, callback, data))
        return len(self.handlers)

    def emit_activate(self):
        for signal, callback, data in list(self.handlers):
            if signal == "activate":
                callback(self, *data)

    def click(self):
        self.emit_activate()

    def destroy(self):
        self.destroyed = True


class FakeCheckMenuItem(FakeWidget):
    def __init__(self, label=""):
        super().__init__(label)
        self.active = False

    def get_active(self):
        return self.active

    def set_active(self, value):
        # Like GTK, a change of state made in code is announced through "activate" too.
        if bool(value) != self.active:
            self.active = bool(value)
            self.emit_activate()

    def click(self):
        # A click flips the box first and then emits "activate".
        self.active = not self.active
        self.emit_activate()


class FakeSeparator(FakeWidget):
    pass


class FakeMenu(FakeWidget):
    def __init__(self):
        super().__init__()
        self.children = []
        self.shown = False

    def append(self, widget):
        self.children.append(widget)

    def show_all(self):
        self.shown = True


class FakeGLib:
    """idle_add queues callbacks; run_pending() plays the part of the GTK main loop."""

    def __init__(self):
        self.queue = []
        self.cond = threading.Condition()

    def idle_add(self, callback, *args):
        with self.cond:
            self.queue.append((callback, args))
            self.cond.notify_all()
        return len(self.queue)

    def pending(self):
        with self.cond:
            return len(self.queue)

    def run_pending(self):
        with self.cond:
            items, self.queue = self.queue, []
        for callback, args in items:
            if callback(*args):
                self.idle_add(callback, *args)
        return bool(items)

    def wait(self, timeout):
        with self.cond:
            if not self.queue:
                self.cond.wait(timeout)


class FakeGtk:
    Menu = FakeMenu
    MenuItem = FakeWidget
    CheckMenuItem = FakeCheckMenuItem
    SeparatorMenuItem = FakeSeparator

    def __init__(self, glib, display_ok=True):
        self.glib = glib
        self.display_ok = display_ok
        self.quit_calls = 0
        self.main_thread = None
        self._quit = threading.Event()

    def init_check(self, argv):
        return (self.display_ok, argv)

    def main(self):
        self.main_thread = threading.current_thread()
        while not self._quit.is_set():
            if not self.glib.run_pending():
                self.glib.wait(0.02)

    def main_quit(self):
        self.quit_calls += 1
        self._quit.set()


class FakeIndicator:
    def __init__(self, ident, icon, category):
        self.ident = ident
        self.category = category
        self.icon = icon
        self.icon_desc = None
        self.icon_sets = 0
        self.label = None
        self.label_sets = 0
        self.title = None
        self.menu = None
        self.menu_sets = 0
        self.status = None
        self.secondary = None
        self.stale_target_menus = 0
        self.signals = {}

    def set_title(self, title):
        self.title = title

    def set_icon_full(self, path, desc):
        self.icon, self.icon_desc = path, desc
        self.icon_sets += 1

    def set_label(self, label, guide):
        self.label = label
        self.label_sets += 1

    def set_menu(self, menu):
        # libayatana-appindicator walks up from the current middle-click target when the menu
        # is replaced; a target from the old menu makes it log a Gtk-CRITICAL. So the target
        # must be cleared (or already belong to the new menu) whenever set_menu is called.
        if self.secondary is not None and self.secondary not in menu.children:
            self.stale_target_menus += 1
        self.menu = menu
        self.menu_sets += 1

    def set_status(self, status):
        self.status = status

    def set_secondary_activate_target(self, widget):
        self.secondary = widget

    def connect(self, signal, callback):
        self.signals[signal] = callback


def make_indicator_module(namespace):
    mod = types.ModuleType("gi.repository." + namespace)
    created = []

    class Indicator(FakeIndicator):
        fail = False

        @classmethod
        def new(cls, ident, icon, category):
            if cls.fail:
                raise RuntimeError("cannot register")
            indicator = cls(ident, icon, category)
            created.append(indicator)
            return indicator

    mod.Indicator = Indicator
    mod.IndicatorCategory = types.SimpleNamespace(APPLICATION_STATUS="application-status")
    mod.IndicatorStatus = types.SimpleNamespace(ACTIVE="active", PASSIVE="passive",
                                                ATTENTION="attention")
    mod.created = created
    return mod


class FakeNotify:
    """Stands in for gi.repository.Notify (libnotify)."""

    def __init__(self, show_error=None):
        self.inited = None
        self.shown = []
        self.show_error = show_error
        outer = self

        class Notification:
            def __init__(self, title, body, icon):
                self.args = (title, body, icon)

            @classmethod
            def new(cls, title, body, icon):
                return cls(title, body, icon)

            def show(self):
                if outer.show_error:
                    raise outer.show_error
                outer.shown.append(self.args)
                return True

        self.Notification = Notification

    def is_initted(self):
        return self.inited is not None

    def init(self, name):
        self.inited = name
        return True


class FakeGi:
    """A fake ``gi`` package, installed into sys.modules for the duration of a test."""

    def __init__(self, namespaces=("Gtk", "AyatanaAppIndicator3", "AppIndicator3"),
                 display_ok=True, notify=None):
        self.glib = FakeGLib()
        self.gtk = FakeGtk(self.glib, display_ok)
        self.required = {}
        gi = types.ModuleType("gi")

        def require_version(namespace, version):
            if namespace not in namespaces:
                raise ValueError("Namespace %s not available" % namespace)
            self.required[namespace] = version

        gi.require_version = require_version
        repo = types.ModuleType("gi.repository")
        repo.Gtk = self.gtk
        repo.GLib = self.glib
        gi.repository = repo
        self.modules = {"gi": gi, "gi.repository": repo}
        self.indicators = {}
        for namespace in ("AyatanaAppIndicator3", "AppIndicator3"):
            if namespace in namespaces:
                mod = make_indicator_module(namespace)
                setattr(repo, namespace, mod)
                self.modules["gi.repository." + namespace] = mod
                self.indicators[namespace] = mod
        if notify is not None:
            repo.Notify = notify
            self.modules["gi.repository.Notify"] = notify

    def install(self, test):
        patcher = mock.patch.dict(sys.modules, self.modules)
        patcher.start()
        test.addCleanup(patcher.stop)
        return self


class FakeShell:
    """The parts of core.Shell the tray uses, with the same menu layout."""

    demo = False

    def __init__(self):
        self.icons_dir = ICONS
        self.state = "normal"
        self.label = "…"
        self.info = ["正在启动本地服务…"]
        self.ready = False
        self.autostart = False
        self.toggle_works = True
        self.fail = False
        self.invoked = []
        self.invoke_threads = []

    def title(self):
        return self.label

    def tooltip(self):
        return APP_NAME

    def icon_state(self):
        return self.state

    def icon_path(self, state=None, kind="ico"):
        return os.path.join(ICONS, "%s.%s" % (core.ICON_FILES[state or self.state], kind))

    def menu(self):
        items = [MenuItem("info", line, None, False, False, False) for line in self.info]
        items += [
            SEPARATOR,
            MenuItem("action", "打开面板", "open_panel", True, False, True),
            MenuItem("action", "立即刷新", "refresh_now", self.ready, False, False),
            SEPARATOR,
            MenuItem("action", "开机自动启动", "toggle_autostart", True, self.autostart, False),
            SEPARATOR,
            MenuItem("action", "退出 " + APP_NAME, "quit", True, False, False),
        ]
        return items

    def invoke(self, action):
        self.invoke_threads.append(threading.current_thread())
        if self.fail:
            self.invoked.append(action)
            raise RuntimeError("boom")
        if action == "toggle_autostart" and self.toggle_works:
            self.autostart = not self.autostart
        self.invoked.append(action)


def labels(menu):
    return [w.label for w in menu.children]


def widget(menu, label):
    return next(w for w in menu.children if w.label == label)


# ------------------------------------------------------------------ create_tray

class CreateTrayTests(unittest.TestCase):
    def test_no_graphical_session(self):
        fake = FakeGi().install(self)
        self.assertIsNone(linux.create_tray(FakeShell(), env={}))
        self.assertEqual(fake.required, {}, "gi must not be touched without a display")

    def test_wayland_alone_is_enough(self):
        FakeGi().install(self)
        tray = linux.create_tray(FakeShell(), env={"WAYLAND_DISPLAY": "wayland-0"})
        self.assertIsInstance(tray, linux.IndicatorTray)
        self.assertEqual(tray.name, "appindicator")

    def test_without_pygobject(self):
        with mock.patch.dict(sys.modules, {"gi": None}):
            self.assertIsNone(linux.create_tray(FakeShell(), env={"DISPLAY": ":0"}))

    def test_without_indicator_library(self):
        FakeGi(namespaces=("Gtk",)).install(self)
        self.assertIsNone(linux.create_tray(FakeShell(), env={"DISPLAY": ":0"}))

    def test_prefers_ayatana(self):
        fake = FakeGi().install(self)
        linux.create_tray(FakeShell(), env={"DISPLAY": ":0"})
        self.assertEqual(fake.required, {"Gtk": "3.0", "AyatanaAppIndicator3": "0.1"})
        self.assertEqual(len(fake.indicators["AyatanaAppIndicator3"].created), 1)
        self.assertEqual(fake.indicators["AppIndicator3"].created, [])

    def test_falls_back_to_appindicator3(self):
        fake = FakeGi(namespaces=("Gtk", "AppIndicator3")).install(self)
        tray = linux.create_tray(FakeShell(), env={"DISPLAY": ":0"})
        self.assertIsNotNone(tray)
        self.assertEqual(fake.required["AppIndicator3"], "0.1")
        self.assertEqual(len(fake.indicators["AppIndicator3"].created), 1)

    def test_display_that_cannot_be_opened(self):
        FakeGi(display_ok=False).install(self)
        self.assertIsNone(linux.create_tray(FakeShell(), env={"DISPLAY": ":99"}))

    def test_indicator_failure_means_no_tray(self):
        fake = FakeGi().install(self)
        fake.indicators["AyatanaAppIndicator3"].Indicator.fail = True
        self.assertIsNone(linux.create_tray(FakeShell(), env={"DISPLAY": ":0"}))

    def test_core_factory(self):
        FakeGi().install(self)
        shell = FakeShell()
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            self.assertIsInstance(core.create_tray(shell, platform="linux"), linux.IndicatorTray)
        with mock.patch.dict(os.environ):
            os.environ.pop("DISPLAY", None)
            os.environ.pop("WAYLAND_DISPLAY", None)
            self.assertIsInstance(core.create_tray(shell, platform="linux"), core.HeadlessTray)


# ------------------------------------------------------------------ IndicatorTray

class IndicatorTrayTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGi().install(self)
        self.shell = FakeShell()
        self.tray = linux.create_tray(self.shell, env={"DISPLAY": ":0"})
        self.indicator = self.fake.indicators["AyatanaAppIndicator3"].created[0]

    def refresh(self):
        self.tray.refresh()
        self.fake.glib.run_pending()

    def wait_invoked(self, count=1):
        self.assertTrue(wait_for(lambda: len(self.shell.invoked) >= count))
        # The worker thread asks for a refresh once the action is done.
        self.assertTrue(wait_for(lambda: self.fake.glib.pending() > 0))

    def test_initial_state(self):
        ind = self.indicator
        self.assertEqual(ind.ident, "slai-panel")
        self.assertEqual(ind.category, "application-status")
        self.assertEqual(ind.status, "active")
        self.assertEqual(ind.title, APP_NAME)
        self.assertEqual(ind.icon, os.path.join(ICONS, "tray.png"))
        self.assertTrue(os.path.isfile(ind.icon))
        self.assertEqual(ind.icon_desc, APP_NAME)
        self.assertEqual(ind.label, "…")
        menu = ind.menu
        self.assertTrue(menu.shown)
        self.assertEqual(labels(menu), ["正在启动本地服务…", "", "打开面板", "立即刷新", "",
                                        "开机自动启动", "", "退出 " + APP_NAME])
        info = menu.children[0]
        self.assertFalse(info.sensitive)
        self.assertEqual(info.handlers, [], "status lines are not clickable")
        self.assertIsInstance(menu.children[1], FakeSeparator)
        self.assertTrue(widget(menu, "打开面板").sensitive)
        self.assertFalse(widget(menu, "立即刷新").sensitive)
        autostart = widget(menu, "开机自动启动")
        self.assertIsInstance(autostart, FakeCheckMenuItem)
        self.assertFalse(autostart.active)
        self.assertNotIsInstance(widget(menu, "退出 " + APP_NAME), FakeCheckMenuItem)
        self.assertIs(ind.secondary, widget(menu, "打开面板"))
        self.assertEqual(ind.stale_target_menus, 0)
        self.assertIn("connection-changed", ind.signals)

    def test_refresh_is_queued_and_coalesced(self):
        self.shell.label = "▶3 ⏳1"
        done = threading.Event()

        def from_other_thread():
            for _ in range(3):
                self.tray.refresh()
            done.set()

        threading.Thread(target=from_other_thread).start()
        self.assertTrue(done.wait(2))
        self.assertEqual(self.fake.glib.pending(), 1)
        self.assertEqual(self.indicator.label, "…", "nothing changes off the main loop")
        self.fake.glib.run_pending()
        self.assertEqual(self.indicator.label, "▶3 ⏳1")
        self.tray.refresh()
        self.assertEqual(self.fake.glib.pending(), 1, "a new refresh can be queued afterwards")

    def test_unchanged_refresh_touches_nothing(self):
        ind = self.indicator
        before = (ind.icon_sets, ind.label_sets, ind.menu_sets)
        self.refresh()
        self.assertEqual((ind.icon_sets, ind.label_sets, ind.menu_sets), before)

    def test_status_change_updates_widgets_in_place(self):
        ind = self.indicator
        menu = ind.menu
        self.shell.info = ["数据正常 · 更新于 10:00"]
        self.shell.label = "⚠︎ ▶3 ⏳1"
        self.shell.state = "alert"
        self.shell.ready = True
        self.refresh()
        self.assertIs(ind.menu, menu, "same layout, so the open menu is not replaced")
        self.assertEqual(ind.menu_sets, 1)
        self.assertEqual(menu.children[0].label, "数据正常 · 更新于 10:00")
        self.assertTrue(widget(menu, "立即刷新").sensitive)
        self.assertEqual(ind.label, "⚠︎ ▶3 ⏳1")
        self.assertEqual(ind.icon, os.path.join(ICONS, "tray-alert.png"))
        self.assertIn("要留意", ind.icon_desc)
        self.shell.state = "error"
        self.refresh()
        self.assertEqual(ind.icon, os.path.join(ICONS, "tray-error.png"))
        self.assertIn("出错", ind.icon_desc)

    def test_layout_change_rebuilds_menu(self):
        ind = self.indicator
        old = ind.menu
        self.shell.info = ["数据正常", "我的：运行 1 任务 / 8 卡"]
        self.refresh()
        self.assertIsNot(ind.menu, old)
        self.assertTrue(old.destroyed)
        self.assertEqual(labels(ind.menu)[:2], ["数据正常", "我的：运行 1 任务 / 8 卡"])
        self.assertIs(ind.secondary, widget(ind.menu, "打开面板"))
        self.assertEqual(ind.stale_target_menus, 0,
                         "the old middle-click target must be cleared before set_menu")

    def test_repeated_rebuilds_never_pass_a_stale_target(self):
        ind = self.indicator
        for lines in (["a", "b"], ["a"], ["a", "b", "c"], ["x"]):
            self.shell.info = lines
            self.refresh()
            self.assertIs(ind.secondary, widget(ind.menu, "打开面板"))
        self.assertEqual(ind.menu_sets, 5)
        self.assertEqual(ind.stale_target_menus, 0)

    def test_indicator_without_middle_click_support(self):
        # Older libappindicator builds have no set_secondary_activate_target; PyGObject then
        # raises AttributeError, and the menu must still be built and replaced.
        def missing(self):
            raise AttributeError("set_secondary_activate_target")

        fake = FakeGi().install(self)
        fake.indicators["AyatanaAppIndicator3"].Indicator.set_secondary_activate_target = \
            property(missing)
        shell = FakeShell()
        tray = linux.create_tray(shell, env={"DISPLAY": ":0"})
        ind = fake.indicators["AyatanaAppIndicator3"].created[0]
        first = ind.menu
        self.assertIsNotNone(first)
        shell.info = ["数据正常", "第二行"]
        tray.refresh()
        fake.glib.run_pending()
        self.assertIsNot(ind.menu, first)
        self.assertEqual(labels(ind.menu)[:2], ["数据正常", "第二行"])

    def test_check_state_from_code_does_not_run_the_action(self):
        self.shell.autostart = True
        self.refresh()
        self.assertTrue(widget(self.indicator.menu, "开机自动启动").active)
        time.sleep(0.05)
        self.assertEqual(self.shell.invoked, [])

    def test_click_runs_action_on_a_worker_thread(self):
        widget(self.indicator.menu, "打开面板").click()
        self.wait_invoked()
        self.assertEqual(self.shell.invoked, ["open_panel"])
        self.assertIsNot(self.shell.invoke_threads[0], threading.main_thread())
        self.fake.glib.run_pending()

    def test_check_box_follows_the_real_state(self):
        box = widget(self.indicator.menu, "开机自动启动")
        self.shell.toggle_works = False  # the setting could not be changed
        box.click()
        self.assertTrue(box.active, "GTK flips the box at once")
        self.wait_invoked()
        self.fake.glib.run_pending()
        self.assertFalse(box.active, "and the refresh puts it back")
        self.shell.toggle_works = True
        box.click()
        self.wait_invoked(2)
        self.fake.glib.run_pending()
        self.assertTrue(box.active)
        self.assertTrue(self.shell.autostart)
        self.assertEqual(self.shell.invoked, ["toggle_autostart", "toggle_autostart"])

    def test_failing_action_still_refreshes(self):
        self.shell.fail = True
        with self.assertLogs("scpanel.desktop.linux", "WARNING"):
            widget(self.indicator.menu, "立即刷新").click()
            self.wait_invoked()
        self.fake.glib.run_pending()

    def test_stop_ends_run(self):
        runner = threading.Thread(target=self.tray.run)
        runner.start()
        self.assertTrue(wait_for(lambda: self.fake.gtk.main_thread is not None))
        self.tray.stop()
        self.tray.stop()
        runner.join(3)
        self.assertFalse(runner.is_alive())
        self.assertEqual(self.fake.gtk.quit_calls, 1)
        self.assertEqual(self.indicator.status, "passive")
        self.tray.refresh()
        self.assertEqual(self.fake.glib.pending(), 0, "no refresh after stop")

    def test_stop_before_run(self):
        self.tray.stop()
        runner = threading.Thread(target=self.tray.run)
        runner.start()
        runner.join(3)
        self.assertFalse(runner.is_alive())

    def test_notify_uses_the_app_icon(self):
        with mock.patch.object(linux, "send_notification", return_value=True) as send:
            self.assertTrue(self.tray.notify("任务完成", "train-1 已完成"))
        send.assert_called_once_with("任务完成", "train-1 已完成",
                                     os.path.join(ICONS, "app-128.png"))

    def test_with_the_real_shell(self):
        tmp = tempfile.mkdtemp(prefix="scpanel-linux-")
        self.addCleanup(shutil.rmtree, tmp, True)
        args = argparse.Namespace(demo=True, data_dir=tmp, background=True, self_test=None,
                                  quit=False, autostart=None)
        shell = core.Shell(args)
        tray = linux.create_tray(shell, env={"DISPLAY": ":0"})
        ind = self.fake.indicators["AyatanaAppIndicator3"].created[-1]
        self.assertTrue(os.path.isfile(ind.icon))
        box = widget(ind.menu, "开机自动启动")
        self.assertIsInstance(box, FakeCheckMenuItem)
        self.assertFalse(box.sensitive, "no login item for demo data")
        checks = [w for w in ind.menu.children if isinstance(w, FakeCheckMenuItem)]
        self.assertEqual(checks, [box], "plain actions carry checked=False and stay plain")
        self.assertIs(ind.secondary, widget(ind.menu, "打开面板"))
        tray.stop()


# ------------------------------------------------------------------ notifications

class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.icon = os.path.join(ICONS, "app-128.png")

    def popen(self, returncode=0, stderr=b""):
        proc = mock.Mock()
        proc.returncode = returncode
        proc.communicate.return_value = (None, stderr)
        return mock.patch.object(linux.subprocess, "Popen", return_value=proc), proc

    def test_notify_send_arguments(self):
        patcher, proc = self.popen()
        with mock.patch.object(linux.shutil, "which", return_value="/usr/bin/notify-send"), \
                patcher as popen:
            self.assertTrue(linux.send_notification("任务\n完成", "正文\x07" + "长" * 500,
                                                    self.icon))
        args, kwargs = popen.call_args
        cmd = args[0]
        self.assertEqual(cmd[:6], ["/usr/bin/notify-send", "-a", APP_NAME, "-i", self.icon, "--"])
        self.assertEqual(cmd[6], "任务 完成")
        self.assertEqual(len(cmd[7]), linux.BODY_LIMIT)
        self.assertTrue(cmd[7].startswith("正文 长"))
        self.assertTrue(cmd[7].endswith("…"))
        self.assertNotIn("shell", kwargs)
        self.assertTrue(kwargs["close_fds"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(wait_for(lambda: proc.communicate.called), "notify-send is reaped")

    def test_title_that_looks_like_an_option(self):
        cmd = linux.notify_send_command("notify-send", "-u critical", "b", None)
        self.assertEqual(cmd[-3:], ["--", "-u critical", "b"])
        self.assertNotIn("-i", cmd, "a missing icon is left out")

    def test_libnotify_fallback(self):
        notify = FakeNotify()
        FakeGi(namespaces=("Gtk", "Notify"), notify=notify).install(self)
        with mock.patch.object(linux.shutil, "which", return_value=None):
            self.assertTrue(linux.send_notification("标题", "正文\n第二行", self.icon))
        self.assertEqual(notify.inited, APP_NAME)
        self.assertEqual(notify.shown, [("标题", "正文 第二行", self.icon)])

    def test_libnotify_error(self):
        notify = FakeNotify(show_error=RuntimeError("no notification service"))
        FakeGi(namespaces=("Gtk", "Notify"), notify=notify).install(self)
        with mock.patch.object(linux.shutil, "which", return_value=None), \
                self.assertLogs("scpanel.desktop.linux", "WARNING"):
            self.assertFalse(linux.send_notification("t", "b"))

    def test_nothing_available(self):
        with mock.patch.object(linux.shutil, "which", return_value=None), \
                mock.patch.dict(sys.modules, {"gi": None}):
            self.assertFalse(linux.send_notification("t", "b"))

    def test_notify_send_that_cannot_start(self):
        with mock.patch.object(linux.shutil, "which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(linux.subprocess, "Popen", side_effect=OSError("denied")), \
                mock.patch.dict(sys.modules, {"gi": None}), \
                self.assertLogs("scpanel.desktop.linux", "WARNING"):
            self.assertFalse(linux.send_notification("t", "b"))

    def test_reaper_logs_failures_and_kills_stuck_processes(self):
        proc = mock.Mock()
        proc.returncode = 1
        proc.communicate.return_value = (None, b"GDBus.Error: no service\nmore")
        with self.assertLogs("scpanel.desktop.linux", "WARNING") as logs:
            linux._reap(proc)
        self.assertIn("GDBus.Error: no service", logs.output[0])
        stuck = mock.Mock()
        stuck.communicate.side_effect = [subprocess.TimeoutExpired("notify-send", 30), (None, b"")]
        with self.assertLogs("scpanel.desktop.linux", "WARNING"):
            linux._reap(stuck)
        stuck.kill.assert_called_once_with()

    def test_clean_text(self):
        self.assertEqual(linux.clean_text("a\tb\r\nc\x00d\x7f\x85e", 50), "a b c d e")
        self.assertEqual(linux.clean_text(None, 5), "")
        self.assertEqual(linux.clean_text("abcdef", 4), "abc…")


# ------------------------------------------------------------------ packaging scripts

def _shell():
    # dash is /bin/sh on Debian and Ubuntu; prefer it where it exists, as CI installs with sh.
    return shutil.which("dash") or shutil.which("sh")


def parse_exec(value):
    """Split a desktop entry Exec value the way the Desktop Entry Specification does."""
    unescaped, i = [], 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            unescaped.append({"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(value[i + 1],
                                                                             value[i + 1]))
            i += 2
            continue
        unescaped.append(ch)
        i += 1
    text = "".join(unescaped)
    args, current, quoted, i = [], None, False, 0
    while i < len(text):
        ch = text[i]
        if quoted:
            if ch == "\\" and i + 1 < len(text) and text[i + 1] in '"`$\\':
                current.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                quoted = False
            else:
                current.append(ch)
        elif ch == '"':
            quoted = True
            current = current if current is not None else []
        elif ch == " ":
            if current is not None:
                args.append("".join(current))
                current = None
        else:
            current = (current if current is not None else []) + [ch]
        i += 1
    if current is not None:
        args.append("".join(current))
    return [a.replace("%%", "%") for a in args]


def desktop_values(path):
    groups, group = {}, None
    with open(path, "r", encoding="utf-8") as f:
        for line in f.read().splitlines():
            if line.startswith("["):
                group = groups.setdefault(line.strip("[]"), {})
            elif "=" in line:
                key, value = line.split("=", 1)
                group[key] = value
    return groups


@unittest.skipIf(os.name == "nt" or _shell() is None, "POSIX shell scripts")
class InstallScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="scpanel-install-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A home directory whose path needs quoting everywhere: space, quotes, a dollar sign.
        self.home = os.path.join(self.tmp, "home dir's \"q\" $x")
        os.makedirs(self.home)
        self.fake_bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.fake_bin)
        self.set_os("Linux")
        # Every run of a stand-in program (make_release) is recorded here.
        self.calls_log = os.path.join(self.tmp, "calls.log")

    def set_os(self, name):
        path = os.path.join(self.fake_bin, "uname")
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho %s\n" % name)
        os.chmod(path, 0o755)

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items()
               if k not in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "SCPANEL_HOME", "PYTHONPATH",
                            "SCPANEL_LAUNCHER")}
        env["HOME"] = self.home
        env["PATH"] = self.fake_bin + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")
        env.update(extra)
        return env

    def run_sh(self, script, *args, env=None, cwd=None):
        return subprocess.run([_shell(), script] + list(args), env=env or self.env(),
                              cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=120, universal_newlines=True,
                              encoding="utf-8")

    def calls(self):
        """Runs of the stand-in programs so far, oldest first."""
        if not os.path.exists(self.calls_log):
            return []
        with open(self.calls_log, "r", encoding="utf-8") as f:
            return [types.SimpleNamespace(version=v, cwd=c, args=a)
                    for v, c, a in (line.split("|", 2) for line in f.read().splitlines())]

    def forget_calls(self):
        if os.path.exists(self.calls_log):
            os.remove(self.calls_log)

    def home_cwd(self):
        # What pwd -P prints in the home directory (the temporary folder may be a symlink).
        return os.path.realpath(self.home)

    def fake_icon_cache_tool(self):
        """A gtk-update-icon-cache that only records its arguments; returns the record file."""
        log = os.path.join(self.tmp, "icon-cache.log")
        path = os.path.join(self.fake_bin, "gtk-update-icon-cache")
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nprintf '%%s\\n' \"$*\" >> %s\n" % shlex.quote(log))
        os.chmod(path, 0o755)
        return log

    def paths(self, data=None, config=None):
        data = data or os.path.join(self.home, ".local", "share")
        config = config or os.path.join(self.home, ".config")
        return types.SimpleNamespace(
            launcher=os.path.join(self.home, ".local", "bin", "slai-panel"),
            app_dir=os.path.join(data, "slai-panel"),
            desktop=os.path.join(data, "applications", "slai-panel.desktop"),
            icons=[os.path.join(data, "icons", "hicolor", "%dx%d" % (s, s), "apps",
                                "slai-panel.png") for s in (48, 128, 256, 512)],
            autostart=os.path.join(config, "autostart", "slai-panel.desktop"),
            panel_data=os.path.join(data, "scpanel"))

    def launcher_value(self, launcher, name):
        """The value the launcher assigns to ``name``, as sh reads it (quoting included)."""
        script = 'eval "$(grep "^%s=" "$1")"; printf %%s "$%s"' % (name, name)
        return subprocess.run(["sh", "-c", script, "sh", launcher], stdout=subprocess.PIPE,
                              universal_newlines=True, check=True).stdout

    def check_desktop_entry(self, p):
        entry = desktop_values(p.desktop)
        main = entry["Desktop Entry"]
        self.assertEqual(main["Name"], APP_NAME)
        self.assertEqual(main["Name[en]"], "SLAI Panel")
        self.assertEqual(main["Icon"], "slai-panel")
        self.assertEqual(main["Terminal"], "false")
        self.assertEqual(main["Actions"], "Quit;")
        self.assertEqual(parse_exec(main["Exec"]), [p.launcher, "app"])
        self.assertEqual(parse_exec(entry["Desktop Action Quit"]["Exec"]),
                         [p.launcher, "app", "--quit"])
        validator = shutil.which("desktop-file-validate")
        if validator:
            r = subprocess.run([validator, p.desktop], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, universal_newlines=True)
            self.assertEqual(r.returncode, 0, r.stdout)

    def test_source_install_then_uninstall(self):
        r = self.run_sh(INSTALL_SH)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("源码安装", r.stdout)
        p = self.paths()
        lib = os.path.join(p.app_dir, "lib", "scpanel")
        self.assertTrue(os.path.isfile(os.path.join(lib, "__main__.py")))
        self.assertTrue(os.path.isfile(os.path.join(lib, "web", "index.html")))
        self.assertTrue(os.path.isfile(os.path.join(lib, "desktop", "icons", "tray.png")))
        for top, dirs, files in os.walk(lib):
            self.assertNotIn("__pycache__", dirs)
            self.assertFalse([f for f in files if f.endswith(".pyc") or f.startswith("._")])
        self.assertTrue(os.access(p.launcher, os.X_OK))
        with open(p.launcher, "r", encoding="utf-8") as f:
            launcher = f.read()
        self.assertIn("SCPANEL_LAUNCHER=", launcher)
        self.assertIn("export SCPANEL_LAUNCHER", launcher)
        # "python -m" would put the current directory ahead of the installed copy.
        self.assertNotIn("-m scpanel", launcher)
        self.assertIn("unset PYTHONPATH PYTHONHOME\n", launcher)
        # Run from elsewhere so only the installed copy can provide the package.
        out = subprocess.run([p.launcher, "version"], env=self.env(), cwd=self.tmp,
                             stdout=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "scpanel %s" % __version__)
        self.assertEqual(self.launcher_value(p.launcher, "SCPANEL_LAUNCHER"), p.launcher)
        # exec <python> -c <code> <program folder> "$@": the program folder is passed in.
        exec_line = launcher.rstrip("\n").splitlines()[-1]
        argv = shlex.split(exec_line)
        self.assertEqual(argv[0], "exec")
        self.assertEqual(argv[2], "-c")
        self.assertEqual(argv[4:], [os.path.join(p.app_dir, "lib"), "$@"])
        self.check_desktop_entry(p)
        hicolor = os.path.join(self.home, ".local", "share", "icons", "hicolor")
        self.assertFalse(os.path.exists(os.path.join(hicolor, "icon-theme.cache")))
        for icon in p.icons:
            self.assertTrue(os.path.isfile(icon), icon)
        copy = os.path.join(p.app_dir, "install.sh")
        self.assertTrue(os.access(copy, os.X_OK))

        # Uninstall with the copy kept in the program folder; data and a running copy's
        # state file (a live process id, as written by the app) are handled.
        os.makedirs(p.panel_data)
        with open(os.path.join(p.panel_data, "config.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        with open(os.path.join(p.panel_data, "desktop.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": 1, "secret": "x"}, f)
        os.makedirs(os.path.dirname(p.autostart))
        with open(p.autostart, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\n")
        r = self.run_sh(copy, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("退出", r.stdout)
        self.assertIn(p.panel_data, r.stdout)
        for path in [p.launcher, p.desktop, p.autostart, p.app_dir] + p.icons:
            self.assertFalse(os.path.exists(path), path)
        self.assertTrue(os.path.isfile(os.path.join(p.panel_data, "config.json")))

    def make_release(self, version="9.9.9", broken=False):
        """A release archive as build.sh makes it, with a stand-in for the PyInstaller build.

        The stand-in records "<version>|<working directory>|<arguments>" in self.calls_log on
        every run. With broken=True its "version" fails the way a binary built against a newer
        C library does."""
        top = os.path.join(self.tmp, "release-" + version)
        dist = os.path.join(top, "dist")
        build = os.path.join(dist, "slai-panel")
        icons = os.path.join(build, "_internal", "scpanel", "desktop", "icons")
        os.makedirs(icons)
        for name in os.listdir(ICONS):
            shutil.copy(os.path.join(ICONS, name), icons)
        exe = os.path.join(build, "slai-panel")
        if broken:
            version_cmd = ('echo "slai-panel: /lib/x86_64-linux-gnu/libc.so.6: '
                           'version GLIBC_2.31 not found" >&2; exit 1')
        else:
            version_cmd = 'echo "scpanel %s"; exit 0' % version
        with open(exe, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\n'
                    'printf "%%s|%%s|%%s\\n" %s "$(pwd -P)" "$*" >> %s\n'
                    'if [ "$1" = version ]; then %s; fi\n'
                    'echo "launcher=$SCPANEL_LAUNCHER"\necho "args=$*"\n'
                    % (version, shlex.quote(self.calls_log), version_cmd))
        os.chmod(exe, 0o755)
        archive = load_pack().pack(dist, version, "x86_64")
        unpacked = os.path.join(top, "unpacked")
        os.makedirs(unpacked)
        subprocess.run(["tar", "-xzf", archive, "-C", unpacked], check=True)
        return os.path.join(unpacked, "slai-panel-%s" % version)

    def test_binary_install_from_release_archive(self):
        release = self.make_release()
        r = self.run_sh(os.path.join(release, "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("预编译版", r.stdout)
        self.assertIn("9.9.9", r.stdout)
        self.assertNotIn("没有检测到托盘", r.stdout)
        p = self.paths()
        self.assertTrue(os.access(os.path.join(p.app_dir, "bundle", "slai-panel"), os.X_OK))
        self.assertFalse(os.path.exists(os.path.join(p.app_dir, "lib")))
        for icon in p.icons:
            self.assertTrue(os.path.isfile(icon), icon)
        self.check_desktop_entry(p)
        out = subprocess.run([p.launcher], env=self.env(), stdout=subprocess.PIPE,
                             universal_newlines=True, timeout=30).stdout.splitlines()
        self.assertEqual(out, ["launcher=" + p.launcher, "args=app"])
        out = subprocess.run([p.launcher, "app", "--quit"], env=self.env(), stdout=subprocess.PIPE,
                             universal_newlines=True, timeout=30).stdout.splitlines()
        self.assertEqual(out[1], "args=app --quit")

    def test_source_launcher_ignores_the_working_directory(self):
        r = self.run_sh(INSTALL_SH)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        p = self.paths()
        # A folder with another scpanel package and a json.py that stops any program importing
        # it, also named in PYTHONPATH: the installed launcher must use neither.
        trap = os.path.join(self.tmp, "trap")
        os.makedirs(os.path.join(trap, "scpanel"))
        files = {"scpanel/__init__.py": '__version__ = "0.0.0-wrong-copy"\n',
                 "scpanel/__main__.py": 'raise SystemExit("wrong copy of scpanel")\n'}
        # Standard modules that runpy itself imports, plus json: none may come from here.
        for mod in ("json", "runpy", "pkgutil", "re", "types", "typing", "enum", "functools"):
            files[mod + ".py"] = 'raise SystemExit("%s.py from the working directory")\n' % mod
        for name, text in files.items():
            with open(os.path.join(trap, name), "w", encoding="utf-8") as f:
                f.write(text)
        env = self.env(PYTHONPATH=trap, SCPANEL_HOME=os.path.join(self.tmp, "data"))
        out = subprocess.run([p.launcher, "version"], env=env, cwd=trap, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "scpanel %s" % __version__, out.stderr)
        # Arguments reach the program unchanged, and json is the standard library's.
        out = subprocess.run([p.launcher, "snapshot", "--demo", "--json"], env=env, cwd=trap,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(json.loads(out.stdout)["demo"])

    def test_programs_run_from_the_home_directory(self):
        # The trial runs, and the copy started by --open, must not use (or hold on to) the
        # folder install.sh was started from.
        release = self.make_release()
        r = self.run_sh(os.path.join(release, "install.sh"), "--open", cwd=release)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已启动", r.stdout)
        self.assertTrue(wait_for(lambda: "app" in [c.args for c in self.calls()], 10),
                        self.calls())
        self.assertEqual([c.args for c in self.calls()], ["version", "version", "app"])
        for call in self.calls():
            self.assertEqual(call.cwd, self.home_cwd(), call)

    def test_existing_login_item_is_left_to_the_app(self):
        release = self.make_release()
        p = self.paths()
        # Switched off in the desktop's settings and pointing at a custom data directory:
        # install.sh must not write a fresh entry over it.
        entry = ("[Desktop Entry]\nType=Application\nName=SLAI\n"
                 "Exec=/elsewhere/slai-panel --background --data-dir /x\nHidden=true\n")
        os.makedirs(os.path.dirname(p.autostart))
        with open(p.autostart, "w", encoding="utf-8") as f:
            f.write(entry)
        r = self.run_sh(os.path.join(release, "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(p.autostart, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), entry)
        runs = [c.args for c in self.calls()]
        self.assertIn("app --autostart refresh", runs)
        self.assertNotIn("app --autostart on", runs)
        # Without a login item the app is not asked about one.
        os.remove(p.autostart)
        self.forget_calls()
        r = self.run_sh(os.path.join(release, "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([c.args for c in self.calls()], ["version", "version"])
        self.assertFalse(os.path.exists(p.autostart))

    def test_update_that_cannot_run_leaves_the_old_install_alone(self):
        old = self.make_release("1.0.0")
        r = self.run_sh(os.path.join(old, "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        p = self.paths()
        with open(p.launcher, "r", encoding="utf-8") as f:
            launcher = f.read()
        with open(p.desktop, "r", encoding="utf-8") as f:
            desktop = f.read()
        # A copy is running on the default data directory (a live process id).
        os.makedirs(p.panel_data)
        with open(os.path.join(p.panel_data, "desktop.json"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "port": 1, "secret": "x"}, f)

        self.forget_calls()
        broken = self.make_release("2.0.0", broken=True)
        r = self.run_sh(os.path.join(broken, "install.sh"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("GLIBC_2.31", r.stderr)
        self.assertIn("已有的安装没有改动", r.stderr)
        # Only the new program was tried; the running copy was not asked to quit.
        self.assertEqual([(c.version, c.args) for c in self.calls()], [("2.0.0", "version")])
        with open(p.launcher, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), launcher)
        with open(p.desktop, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), desktop)
        self.assertEqual(sorted(os.listdir(p.app_dir)), ["bundle", "install.sh"],
                         "no staging folder is left behind")
        out = subprocess.run([p.launcher, "version"], env=self.env(), stdout=subprocess.PIPE,
                             universal_newlines=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "scpanel 1.0.0")

        # A working update tries the new program first, then stops the running copy, and
        # starts the new one again afterwards; all from the home directory.
        self.forget_calls()
        new = self.make_release("3.0.0")
        r = self.run_sh(os.path.join(new, "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("重新启动", r.stdout)
        self.assertTrue(wait_for(lambda: len(self.calls()) >= 4, 10), self.calls())
        self.assertEqual([(c.version, c.args) for c in self.calls()],
                         [("3.0.0", "version"), ("1.0.0", "app --quit"), ("3.0.0", "version"),
                          ("3.0.0", "app --background")])
        for call in self.calls():
            self.assertEqual(call.cwd, self.home_cwd(), call)

    def test_first_install_that_cannot_run_leaves_nothing(self):
        broken = self.make_release("2.0.0", broken=True)
        r = self.run_sh(os.path.join(broken, "install.sh"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        p = self.paths()
        for path in [p.launcher, p.desktop, p.app_dir] + p.icons:
            self.assertFalse(os.path.exists(path), path)

    def test_icon_cache_is_never_created(self):
        log = self.fake_icon_cache_tool()
        release = self.make_release()
        hicolor = os.path.join(self.home, ".local", "share", "icons", "hicolor")
        r = self.run_sh(os.path.join(release, "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(hicolor, "icon-theme.cache")))
        self.assertFalse(os.path.exists(log), "no cache is built where there was none")
        # Removing the icons changes only the size folders; the theme folder itself is
        # touched so that running programs rescan it.
        os.utime(hicolor, (1000000000, 1000000000))
        r = self.run_sh(os.path.join(self.paths().app_dir, "install.sh"), "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertGreater(os.stat(hicolor).st_mtime, 1000000000)
        self.assertFalse(os.path.exists(os.path.join(hicolor, "icon-theme.cache")))
        self.assertFalse(os.path.exists(log))

    def test_existing_icon_cache_is_brought_up_to_date(self):
        log = self.fake_icon_cache_tool()
        hicolor = os.path.join(self.home, ".local", "share", "icons", "hicolor")
        for size in (48, 128, 256, 512):
            os.makedirs(os.path.join(hicolor, "%dx%d" % (size, size), "apps"))
        with open(os.path.join(hicolor, "icon-theme.cache"), "wb") as f:
            f.write(b"made by another program")
        os.utime(hicolor, (1000000000, 1000000000))
        r = self.run_sh(os.path.join(self.make_release(), "install.sh"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertGreater(os.stat(hicolor).st_mtime, 1000000000)
        with open(log, "r", encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines(), ["-q -f -t " + hicolor])

    def test_exported_cdpath(self):
        # With CDPATH exported, cd prints the folder; the script folder must still be found
        # when install.sh is started by a relative path, as the README shows.
        release = self.make_release()
        env = self.env(CDPATH=".:" + os.path.join(self.tmp, "nowhere"))
        r = self.run_sh(os.path.join(os.path.basename(release), "install.sh"), env=env,
                        cwd=os.path.dirname(release))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(self.paths().desktop))

    def test_build_reads_the_version_without_writing_bytecode(self):
        # A stand-in Python that records how build.sh calls it and fails the version read, so
        # the build stops before anything is installed or built.
        log = os.path.join(self.tmp, "python.log")
        fake = os.path.join(self.fake_bin, "fake-python")
        with open(fake, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\n'
                    'eval "last=\\${$#}"\n'
                    'printf "%%s %%s %%s|%%s\\n" "$1" "$2" "$3" "$last" >> %s\n'
                    'case "$*" in *"import scpanel"*) exit 1 ;; esac\n'
                    'exit 0\n' % shlex.quote(log))
        os.chmod(fake, 0o755)
        env = self.env(PYTHON=fake, CDPATH=".:" + os.path.join(self.tmp, "nowhere"))
        r = self.run_sh(os.path.join("packaging", "linux", "build.sh"), env=env,
                        cwd=_util.ROOT)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("版本号", r.stderr)
        with open(log, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
        # -I ignores PYTHONDONTWRITEBYTECODE, so -B must be given; the checkout path arrives as
        # one line even with CDPATH exported.
        self.assertIn("-I -B -c|" + os.path.realpath(_util.ROOT), lines)

    def test_xdg_directories(self):
        data = os.path.join(self.home, "xdg data")
        config = os.path.join(self.home, "xdg config")
        release = self.make_release()
        env = self.env(XDG_DATA_HOME=data, XDG_CONFIG_HOME=config)
        r = self.run_sh(os.path.join(release, "install.sh"), env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        p = self.paths(data, config)
        self.assertTrue(os.path.isfile(p.desktop))
        self.assertTrue(os.path.isdir(os.path.join(p.app_dir, "bundle")))
        os.makedirs(os.path.dirname(p.autostart))
        with open(p.autostart, "w", encoding="utf-8") as f:
            f.write("[Desktop Entry]\n")
        r = self.run_sh(os.path.join(release, "install.sh"), "--uninstall", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(p.desktop))
        self.assertFalse(os.path.exists(p.autostart))

    def test_options(self):
        r = self.run_sh(INSTALL_SH, "-h")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--uninstall", r.stdout)
        r = self.run_sh(INSTALL_SH, "--bogus")
        self.assertEqual(r.returncode, 2)
        r = self.run_sh(INSTALL_SH, "--open", "--uninstall")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local")))

    def test_refuses_without_program_or_on_macos(self):
        lonely = os.path.join(self.tmp, "lonely")
        os.makedirs(lonely)
        shutil.copy(INSTALL_SH, lonely)
        r = self.run_sh(os.path.join(lonely, "install.sh"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("找不到要安装的程序", r.stderr)
        self.set_os("Darwin")
        r = self.run_sh(INSTALL_SH)
        self.assertEqual(r.returncode, 1)
        self.assertIn("macos/install.sh", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local")))

    def test_scripts_parse(self):
        for script in (INSTALL_SH, BUILD_SH):
            r = subprocess.run([_shell(), "-n", script], stderr=subprocess.PIPE,
                               universal_newlines=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.stat(script).st_mode & stat.S_IXUSR, script)

    def test_build_refuses_other_systems(self):
        self.set_os("Darwin")
        r = self.run_sh(BUILD_SH)
        self.assertEqual(r.returncode, 1)
        self.assertIn("Linux", r.stderr)


def load_pack():
    spec = importlib.util.spec_from_file_location("scpanel_linux_pack", PACK_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="scpanel-pack-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pack = load_pack()

    def test_archive_layout(self):
        build = os.path.join(self.tmp, "slai-panel")
        os.makedirs(os.path.join(build, "_internal"))
        exe = os.path.join(build, "slai-panel")
        with open(exe, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        os.chmod(exe, 0o755)
        for name in ("_internal/base_library.zip", "_internal/._base_library.zip", ".DS_Store"):
            with open(os.path.join(build, name), "w", encoding="utf-8") as f:
                f.write("x")
        out = self.pack.pack(self.tmp, "1.2.3", "x86_64")
        self.assertEqual(os.path.basename(out), "slai-panel-1.2.3-linux-x86_64.tar.gz")
        with tarfile.open(out, "r:gz") as tar:
            members = {m.name: m for m in tar.getmembers()}
            top = "slai-panel-1.2.3/"
            self.assertTrue(all(name.startswith(top) or name == top.rstrip("/")
                                for name in members))
            self.assertIn(top + "slai-panel/slai-panel", members)
            self.assertIn(top + "slai-panel/_internal/base_library.zip", members)
            self.assertNotIn(top + "slai-panel/_internal/._base_library.zip", members)
            self.assertNotIn(top + "slai-panel/.DS_Store", members)
            self.assertEqual(members[top + "install.sh"].mode, 0o755)
            if os.name != "nt":  # Windows has no execute bit to carry over
                self.assertTrue(members[top + "slai-panel/slai-panel"].mode & 0o100)
            self.assertIn(top + "LICENSE", members)
            readme = tar.extractfile(members[top + "README.txt"]).read().decode("utf-8")
            self.assertIn("1.2.3", readme)
            self.assertIn("./install.sh", readme)
            for m in members.values():
                self.assertEqual((m.uid, m.gid, m.uname, m.gname), (0, 0, "", ""), m.name)
            with open(INSTALL_SH, "rb") as f:
                self.assertEqual(tar.extractfile(members[top + "install.sh"]).read(), f.read())
        self.assertFalse(os.path.exists(out + ".tmp"))

    def test_missing_build(self):
        with self.assertRaises(SystemExit):
            self.pack.pack(self.tmp, "1.2.3", "x86_64")


# ------------------------------------------------------------------ Windows packaging

# Version string -> Windows file version. Only the leading release segment counts, so a
# pre-release ties with its final release instead of sorting above it.
FILE_VERSIONS = {
    "0.2.0": (0, 2, 0, 0),
    "0.3.0rc1": (0, 3, 0, 0),
    "0.3.0b2": (0, 3, 0, 0),
    "0.3.0.dev2": (0, 3, 0, 0),
    "0.3.0+local.7": (0, 3, 0, 0),
    "1.2": (1, 2, 0, 0),
    "1.2.3.4.5": (1, 2, 3, 4),
    "10.20.30.40": (10, 20, 30, 40),
    "nonsense": (0, 0, 0, 0),
}


def load_version_tuple():
    """version_tuple from slai-panel.spec; the spec as a whole only runs inside PyInstaller."""
    path = os.path.join(WINDOWS_PACKAGING, "slai-panel.spec")
    with open(path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), path)
    func = next(node for node in tree.body
                if isinstance(node, ast.FunctionDef) and node.name == "version_tuple")
    namespace = {"re": re}
    exec(compile(ast.Module(body=[func], type_ignores=[]), path, "exec"), namespace)
    return namespace["version_tuple"]


def _powershell():
    return shutil.which("pwsh") or (shutil.which("powershell") if os.name == "nt" else None)


class WindowsPackagingTests(unittest.TestCase):
    def test_file_version_from_the_spec(self):
        version_tuple = load_version_tuple()
        for version, expected in FILE_VERSIONS.items():
            self.assertEqual(version_tuple(version), expected, version)
        self.assertLessEqual(version_tuple("0.3.0rc1"), version_tuple("0.3.0"))
        self.assertEqual(len(version_tuple(__version__)), 4)

    @unittest.skipUnless(_powershell(), "PowerShell is not installed")
    def test_build_ps1_gives_the_same_file_version(self):
        # The spec stamps the programs and build.ps1 stamps the installer; the two must agree.
        with open(os.path.join(WINDOWS_PACKAGING, "build.ps1"), "r", encoding="utf-8-sig") as f:
            text = f.read()
        m = re.search(r"^function Get-NumericVersion \{.*?^\}", text, re.S | re.M)
        self.assertIsNotNone(m, "Get-NumericVersion not found in build.ps1")
        tmp = tempfile.mkdtemp(prefix="scpanel-ps-")
        self.addCleanup(shutil.rmtree, tmp, True)
        script = os.path.join(tmp, "numeric.ps1")
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(m.group(0) + "\nforeach ($v in $args) { Get-NumericVersion $v }\n")
        cmd = [_powershell(), "-NoProfile", "-NonInteractive"]
        if os.name == "nt":
            cmd += ["-ExecutionPolicy", "Bypass"]
        versions = list(FILE_VERSIONS)
        r = subprocess.run(cmd + ["-File", script] + versions, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stderr)
        version_tuple = load_version_tuple()
        self.assertEqual(r.stdout.split(),
                         [".".join(map(str, version_tuple(v))) for v in versions])

    def test_installer_does_not_reapply_earlier_tasks(self):
        # The tray menu owns autostart after installing; an update must not tick the task again
        # because an earlier install had it ticked.
        with open(os.path.join(WINDOWS_PACKAGING, "slai-panel.iss"), "r",
                  encoding="utf-8-sig") as f:
            text = f.read()
        setup = re.search(r"^\[Setup\]\n(.*?)^\[", text, re.S | re.M).group(1)
        directives = {}
        for line in setup.splitlines():
            if "=" in line and not line.lstrip().startswith((";", "#")):
                key, value = line.split("=", 1)
                directives[key.strip().lower()] = value.strip()
        self.assertEqual(directives.get("useprevioustasks"), "no")
        tasks = re.search(r"^\[Tasks\]\n(.*?)^\[", text, re.S | re.M).group(1)
        autostart = next(line for line in tasks.splitlines()
                         if line.startswith('Name: "autostart"'))
        self.assertIn("Flags: unchecked", autostart)


if __name__ == "__main__":
    unittest.main()
