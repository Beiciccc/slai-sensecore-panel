"""Desktop shell (scpanel.desktop): texts, menu model, notifier, browser lookup, autostart,
single instance, the in-process backend and the self-test flow. No real tray or browser."""

import argparse
import calendar
import http.client
import io
import json
import logging
import os
import signal
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from _util import ROOT

import scpanel.desktop as desktop_pkg
from scpanel import paths
from scpanel.desktop import autostart, core, instance, notifier, window
from scpanel.desktop.backend import Backend
from scpanel.desktop.core import (APP_NAME, MenuItem, Shell, WARN, clip, clip_utf16, icon_state_for,
                                  status_lines, status_title, tooltip_text, utf16_len)
from scpanel.server import TOKEN_HEADER

ENTRY_DIR = os.path.join(ROOT, "packaging")


def reset_logging():
    """Undo setup_logging: close the log file (Windows cannot delete open files)."""
    logger = logging.getLogger("scpanel")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    logger.addHandler(logging.NullHandler())


def summary(status="ok", title="▶3 ⏳1", alerts=0, updated_at="2026-12-07T20:30:00Z",
            mine=True, demo=False):
    s = {"status": status, "title": title, "alerts": alerts, "updated_at": updated_at,
         "ws": {"running_gpus": 40, "queued_gpus": 8, "running_jobs": 12, "queued_jobs": 5},
         "demo": demo}
    s["mine"] = {"running_gpus": 8, "queued_gpus": 2, "running_jobs": 3, "queued_jobs": 1} if mine else None
    return s


def local_clock(iso):
    t = calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    return time.strftime("%H:%M:%S", time.localtime(t))


def get(url, token=None):
    req = urllib.request.Request(url, headers={TOKEN_HEADER: token} if token else {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read()
        finally:
            e.close()


def shell_args(**kw):
    a = {"data_dir": None, "demo": False, "background": False, "quit": False, "autostart": None,
         "self_test": None}
    a.update(kw)
    return argparse.Namespace(**a)


class FakeBackend:
    def __init__(self, state="ready", s=None, error=None):
        self.state = state
        self.error = error
        self._summary = s
        self.port = 4321
        self.base = None
        self.is_alive = True
        self.urls = 0
        self.refreshed = 0
        self.failed_with = None

    def summary(self):
        if isinstance(self._summary, Exception):
            raise self._summary
        return self._summary

    def alive(self):
        return self.is_alive

    def fail(self, message):
        self.state, self.error, self.failed_with = "failed", message, message

    def fail_if_dead(self, message):
        if self.state != "ready" or self.is_alive:
            return False
        self.fail(message)
        return True

    def panel_url(self):
        self.urls += 1
        return "http://127.0.0.1:%d/?c=code%d" % (self.port, self.urls)

    browser_url = panel_url

    def refresh(self):
        self.refreshed += 1

    def start(self):
        self.state = "ready"
        return True

    def stop(self):
        self.state = "stopped"


class FakeTray:
    name = "fake"

    def __init__(self, shell, notify_result=True):
        self.shell = shell
        self.notify_result = notify_result
        self.notes = []
        self.refreshes = 0
        self.started = threading.Event()
        self.stopped = threading.Event()

    def run(self):
        self.started.set()
        self.stopped.wait(120)

    def refresh(self):
        # A real tray reads everything again; make sure that works from this thread.
        self.shell.title()
        self.shell.tooltip()
        self.shell.icon_state()
        self.shell.menu()
        self.refreshes += 1

    def notify(self, title, body):
        self.notes.append((title, body))
        return self.notify_result

    def stop(self):
        self.stopped.set()


class RecordingNotifier:
    def __init__(self):
        self.sent = []

    def method(self):
        return "recording"

    def send(self, title, body):
        self.sent.append((title, body))
        return True


# --------------------------------------------------------------------- texts

class StatusTextTests(unittest.TestCase):
    def test_title_branches_match_the_macos_app(self):
        self.assertEqual(status_title("stopped", None, 0), "…")
        self.assertEqual(status_title("starting", summary(), 0), "…")
        self.assertEqual(status_title("failed", summary(), 0), WARN + " 后端出错")
        self.assertEqual(status_title("ready", None, 0), "…")
        self.assertEqual(status_title("ready", summary(), 3), WARN + " 无响应")
        self.assertEqual(status_title("ready", summary(updated_at=""), 0), "…")
        self.assertEqual(status_title("ready", summary(status="error", updated_at=""), 0), WARN + " 采集出错")
        self.assertEqual(status_title("ready", summary(), 0), "▶3 ⏳1")
        self.assertEqual(status_title("ready", summary(alerts=2), 0), WARN + " ▶3 ⏳1")
        self.assertEqual(status_title("ready", summary(status="setup", title="未设置", updated_at=""), 0),
                         "未设置")
        # A failed round after earlier successes still shows the counts.
        self.assertEqual(status_title("ready", summary(status="error"), 0), "▶3 ⏳1")
        self.assertEqual(WARN, "\u26a0\ufe0e")

    def test_status_lines(self):
        self.assertEqual(status_lines("starting", None, 0, None, False), ["正在启动本地服务…"])
        self.assertEqual(status_lines("stopped", None, 0, None, True), ["正在启动本地服务（演示数据）…"])
        failed = status_lines("failed", None, 0, "x" * 100 + "\n第二行", False)
        self.assertEqual(failed[0], "后端出错：" + "x" * 47 + "…")
        self.assertEqual(failed[1], "可以点下面的“重启后端”再试")
        self.assertEqual(status_lines("ready", None, 0, None, False), ["正在读取数据…"])

        lines = status_lines("ready", summary(alerts=2), 0, None, False)
        self.assertEqual(lines[0], "数据正常 · 更新于 " + local_clock("2026-12-07T20:30:00Z"))
        self.assertEqual(lines[1], "我的：在跑 3 个任务 / 8 张卡 · 在排队 1 个 / 2 张")
        self.assertEqual(lines[2], "所有人：在跑 12 个任务 / 40 张卡 · 在排队 5 个 / 8 张")
        self.assertEqual(lines[3], WARN + " 有 2 件事要留意，打开面板看")

        lines = status_lines("ready", summary(status="stale", mine=False, demo=True), 0, None, True)
        self.assertTrue(lines[0].startswith("数据可能已过期 · 更新于 "))
        self.assertTrue(lines[0].endswith(" · 演示数据"))
        self.assertEqual(lines[1], "没有填账号，只显示所有人的")
        self.assertEqual(len(lines), 3)

        self.assertEqual(status_lines("ready", summary(updated_at=""), 0, None, False), ["正在采集第一轮数据…"])
        self.assertEqual(status_lines("ready", summary(updated_at=""), 0, None, True),
                         ["正在采集第一轮数据（演示数据）…"])
        self.assertEqual(status_lines("ready", summary(status="error", updated_at=""), 0, None, False),
                         ["还没有采集到数据", "打开面板，在“设置 → 自检”里看原因"])
        self.assertEqual(status_lines("ready", summary(status="setup", updated_at=""), 0, None, False),
                         ["还没有设置工作空间", "打开面板完成首次设置"])
        unresponsive = status_lines("ready", summary(updated_at=""), 3, None, False)
        self.assertEqual(unresponsive[0], "本地服务暂时无响应")
        self.assertEqual(status_lines("ready", summary(status="error"), 0, None, False)[0][:7], "取不到活跃任务")
        self.assertEqual(status_lines("ready", summary(status="weird"), 0, None, False)[0][:4], "状态未知")
        # A summary without "mine" at all (older backend) shows no mine line.
        s = summary()
        del s["mine"]
        self.assertFalse(any(line.startswith("我的") or line.startswith("未填写") for line in
                             status_lines("ready", s, 0, None, False)))

    def test_bad_update_time_is_left_out(self):
        self.assertEqual(status_lines("ready", summary(updated_at="yesterday"), 0, None, False)[0], "数据正常")

    def test_tooltip(self):
        tip = tooltip_text("ready", summary(alerts=1), 0, None, False)
        self.assertEqual(tip.split("\n"), [APP_NAME, "我的：在跑 3 个任务 / 8 张卡 · 在排队 1 个 / 2 张",
                                           "所有人：在跑 12 个任务 / 40 张卡 · 在排队 5 个 / 8 张",
                                           WARN + " 有 1 件事要留意"])
        self.assertTrue(tooltip_text("starting", None, 0, None, True).startswith(APP_NAME + "（演示数据）\n"))
        self.assertIn("正在启动本地服务", tooltip_text("stopped", None, 0, None, False))
        self.assertIn("后端出错：boom", tooltip_text("failed", None, 0, "boom", False))
        self.assertIn("正在读取数据", tooltip_text("ready", None, 0, None, False))
        self.assertIn("暂时无响应", tooltip_text("ready", summary(), 5, None, False))
        self.assertIn("首次设置", tooltip_text("ready", summary(status="setup", updated_at=""), 0, None, False))
        self.assertIn("第一轮", tooltip_text("ready", summary(updated_at=""), 0, None, False))
        self.assertIn("还没有采集到数据", tooltip_text("ready", summary(status="error", updated_at=""), 0, None,
                                               False))

    def test_tooltip_fits_the_windows_limit(self):
        huge = dict.fromkeys(("running_gpus", "queued_gpus", "running_jobs", "queued_jobs"), 10 ** 9)
        s = summary(alerts=10 ** 6)
        s["ws"], s["mine"] = dict(huge), dict(huge)
        for args in (("ready", s, 0, None, True), ("failed", None, 0, "错" * 500, True),
                     ("failed", None, 0, "\U0001F600" * 200, True)):
            tip = tooltip_text(*args)
            self.assertLessEqual(utf16_len(tip), 127, args[0])
            self.assertLessEqual(len(tip), 127)
            self.assertTrue(tip.startswith(APP_NAME))
        # Whole lines are dropped first: no number is cut in half.
        tip = tooltip_text("ready", s, 0, None, True)
        self.assertFalse(tip.endswith("…"))

    def test_clip_helpers(self):
        self.assertEqual(clip("abc\ndef", 10), "abc")
        self.assertEqual(clip("\n\nabc", 10), "abc")
        self.assertEqual(clip("abcdef", 4), "abc…")
        self.assertEqual(clip(None, 4), "")
        self.assertEqual(clip_utf16("abc", 3), "abc")
        self.assertEqual(clip_utf16("abcd", 3), "ab…")
        # Characters outside the BMP take two UTF-16 units each.
        self.assertEqual(clip_utf16("\U0001F600" * 3, 5), "\U0001F600" * 2 + "…")
        self.assertEqual(utf16_len("\U0001F600a"), 3)

    def test_icon_state(self):
        self.assertEqual(icon_state_for("starting", None, 0), "normal")
        self.assertEqual(icon_state_for("failed", None, 0), "error")
        self.assertEqual(icon_state_for("ready", None, 0), "normal")
        self.assertEqual(icon_state_for("ready", summary(), 0), "normal")
        self.assertEqual(icon_state_for("ready", summary(alerts=1), 0), "alert")
        self.assertEqual(icon_state_for("ready", summary(alerts=1), 3), "error")
        self.assertEqual(icon_state_for("ready", summary(status="error", updated_at=""), 0), "error")
        self.assertEqual(icon_state_for("ready", summary(updated_at=""), 0), "normal")


# ---------------------------------------------------------------------- shell

class ShellModelTests(unittest.TestCase):
    def make(self, backend=None, demo=False, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.opened = []
        self.open_kw = []

        def open_window(url, profile, focus_existing=True, **kw):
            self.opened.append((url, profile, focus_existing))
            self.open_kw.append(kw)
            return "fake"

        sh = Shell(shell_args(data_dir=tmp.name, demo=demo, **kw), backend=backend or FakeBackend(),
                   tray_factory=FakeTray, open_window=open_window)
        sh.tray = FakeTray(sh)
        return sh

    def test_menu_model(self):
        sh = self.make(FakeBackend("ready", summary(alerts=1)))
        sh.poll()
        with mock.patch.object(autostart, "supported", return_value=True), \
                mock.patch.object(autostart, "is_enabled", return_value=True):
            items = sh.menu()
        self.assertTrue(all(isinstance(i, MenuItem) for i in items))
        info = [i for i in items if i.kind == "info"]
        self.assertEqual([i.label for i in info], status_lines("ready", summary(alerts=1), 0, None, False))
        self.assertTrue(all(not i.enabled and i.action is None for i in info))
        rest = items[len(info):]
        self.assertEqual([(i.kind, i.label, i.action) for i in rest], [
            ("separator", "", None),
            ("action", "打开面板", "open_panel"),
            ("action", "立即刷新", "refresh_now"),
            ("action", "在浏览器中打开", "open_in_browser"),
            ("separator", "", None),
            ("action", "开机自动启动", "toggle_autostart"),
            ("action", "重启后端", "restart_backend"),
            ("separator", "", None),
            ("action", "退出 SLAI 算力面板", "quit"),
        ])
        self.assertEqual([i.label for i in items if i.default], ["打开面板"])
        by_action = {i.action: i for i in items if i.action}
        self.assertTrue(all(i.enabled for i in by_action.values()))
        self.assertTrue(by_action["toggle_autostart"].checked)
        self.assertFalse(by_action["restart_backend"].checked)
        for action in by_action:
            self.assertIn(action, core.ACTIONS)
            self.assertTrue(callable(getattr(sh, action)))

    def test_menu_when_not_ready_and_in_demo_mode(self):
        sh = self.make(FakeBackend("starting"), demo=True)
        with mock.patch.object(autostart, "is_enabled", return_value=True) as enabled:
            items = {i.action: i for i in sh.menu() if i.action}
        enabled.assert_not_called()  # demo copies never touch the login item
        self.assertTrue(items["open_panel"].enabled)
        self.assertFalse(items["refresh_now"].enabled)
        self.assertFalse(items["open_in_browser"].enabled)
        self.assertFalse(items["toggle_autostart"].enabled)
        self.assertFalse(items["toggle_autostart"].checked)
        self.assertTrue(items["restart_backend"].enabled)
        self.assertEqual(sh.menu()[0].label, "正在启动本地服务（演示数据）…")
        self.assertEqual(sh.title(), "…")
        self.assertTrue(sh.tooltip().startswith(APP_NAME + "（演示数据）"))

    def test_icons(self):
        sh = self.make(FakeBackend("ready", summary(alerts=1)))
        self.assertTrue(os.path.isdir(sh.icons_dir))
        self.assertEqual(os.path.basename(sh.icon_path("normal")), "tray.ico")
        self.assertEqual(os.path.basename(sh.icon_path("error", kind="png")), "tray-error.png")
        sh.poll()
        self.assertEqual(sh.icon_state(), "alert")
        self.assertEqual(os.path.basename(sh.icon_path()), "tray-alert.ico")
        for state in ("normal", "alert", "error"):
            for kind in ("ico", "png"):
                self.assertTrue(os.path.isfile(sh.icon_path(state, kind)), (state, kind))
        for name in ("app.ico", "app-48.png", "app-128.png", "app-256.png", "app-512.png"):
            self.assertTrue(os.path.isfile(os.path.join(sh.icons_dir, name)), name)

    def test_poll_counts_failures_and_keeps_the_last_summary(self):
        b = FakeBackend("ready", summary())
        sh = self.make(b)
        sh.poll()
        self.assertEqual(sh.title(), "▶3 ⏳1")
        refreshes = sh.tray.refreshes
        sh.poll()  # nothing changed: the tray is not redrawn
        self.assertEqual(sh.tray.refreshes, refreshes)
        b._summary = RuntimeError("database is locked")
        sh.poll()
        sh.poll()
        self.assertEqual(sh.title(), "▶3 ⏳1")
        sh.poll()
        self.assertEqual(sh.title(), WARN + " 无响应")
        self.assertEqual(sh.icon_state(), "error")
        b._summary = summary(alerts=3)
        sh.poll()
        self.assertEqual(sh.title(), WARN + " ▶3 ⏳1")
        self.assertGreater(sh.tray.refreshes, refreshes)

    def test_poll_notices_a_dead_server_thread(self):
        b = FakeBackend("ready", summary())
        sh = self.make(b)
        b.is_alive = False
        sh.poll()
        self.assertEqual(b.state, "failed")
        self.assertEqual(sh.title(), WARN + " 后端出错")
        self.assertEqual(sh.icon_state(), "error")
        self.assertEqual(sh.notifier.pending(), 1)
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: "0"}):
            delivered = sh.notifier.flush()
        self.assertEqual(delivered[0][0], APP_NAME + "：后端已退出")
        self.assertEqual(sh.tray.notes, delivered)

    def test_invoke(self):
        sh = self.make()
        with mock.patch.object(sh, "refresh_now") as refresh:
            sh.invoke("refresh_now")
            sh.invoke("no_such_action")
            sh.invoke("__init__")
        refresh.assert_called_once_with()

    def wait_for(self, cond, timeout=5):
        deadline = time.time() + timeout
        while not cond():
            if time.time() > deadline:
                self.fail("timed out")
            time.sleep(0.02)

    def test_open_panel(self):
        b = FakeBackend("ready", summary())
        sh = self.make(b)
        sh.base = "/data"
        sh.open_panel()
        self.wait_for(lambda: len(self.opened) == 1)
        url, profile, focus = self.opened[0]
        self.assertIn("?c=code1", url)
        self.assertEqual(profile, paths.webview_dir("/data"))
        self.assertFalse(focus)  # no window of this backend yet
        # Only windows of the browser this copy started, with this copy's exact title.
        self.assertEqual(self.open_kw[0]["title"], APP_NAME)
        self.assertIs(self.open_kw[0]["owned"], sh._browsers)
        sh.notification_clicked()
        self.wait_for(lambda: len(self.opened) == 2)
        self.assertTrue(self.opened[1][2])  # same port: raise the open window
        b.port += 1  # e.g. after a restart on another port: the old window is stale
        sh.invoke("open_panel")
        self.wait_for(lambda: len(self.opened) == 3)
        self.assertFalse(self.opened[2][2])

    def test_open_panel_waits_for_the_backend(self):
        b = FakeBackend("starting")
        sh = self.make(b)
        sh._open_panel()
        self.assertEqual(self.opened, [])
        b.state = "ready"
        sh._after_start()
        self.assertEqual(len(self.opened), 1)
        sh._after_start()
        self.assertEqual(len(self.opened), 1)

    def test_failed_start_explains_itself_to_a_waiting_user(self):
        b = FakeBackend("starting")
        sh = self.make(b)
        sh._open_panel()  # the user launched the app and waits for the window
        b.state, b.error = "failed", "数据库被占用"
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""}):
            sh._after_start()
            sh._after_start()
        self.assertEqual(self.opened, [])
        self.assertEqual(len(sh.tray.notes), 1)
        self.assertIn("数据库被占用", sh.tray.notes[0][1])

    def test_quit_before_the_tray_runs(self):
        sh = self.make()
        sh.tray.run = mock.Mock(side_effect=AssertionError("must not run"))
        sh.quit()
        sh._run_tray()

    def test_foreground_right_goes_to_the_running_copy(self):
        fake = mock.Mock()
        with mock.patch.dict("sys.modules", {"scpanel.desktop.win32": fake}), \
                mock.patch.object(desktop_pkg, "win32", fake, create=True):
            core._allow_foreground({"pid": 1234, "port": 1, "secret": "s"})
            core._allow_foreground(None)
            core._allow_foreground({"pid": "1234"})
            fake.allow_set_foreground.side_effect = OSError("denied")
            core._allow_foreground({"pid": 99})
        self.assertEqual([c[0] for c in fake.allow_set_foreground.call_args_list], [(1234,), (99,)])
        if os.name != "nt":
            window._allow_foreground()  # nothing to do elsewhere

    def test_open_panel_when_the_backend_failed(self):
        sh = self.make(FakeBackend("failed", error="端口不可用"))
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""}):
            sh._open_panel()
        self.assertEqual(self.opened, [])
        self.assertEqual(len(sh.tray.notes), 1)
        self.assertIn("端口不可用", sh.tray.notes[0][1])

    def test_no_window_during_self_test(self):
        sh = self.make(FakeBackend("ready", summary()), self_test="x.json")
        self.assertTrue(sh.background)
        sh._open_panel()
        self.assertEqual(self.opened, [])

    def test_refresh_now(self):
        b = FakeBackend("ready", summary())
        sh = self.make(b)
        sh.refresh_now()
        self.wait_for(lambda: b.refreshed == 1)
        b.state = "starting"
        sh.refresh_now()
        time.sleep(0.1)
        self.assertEqual(b.refreshed, 1)

    def test_open_in_browser(self):
        sh = self.make(FakeBackend("ready", summary()))
        with mock.patch.object(window, "open_in_browser") as opener:
            sh._open_in_browser()
        opener.assert_called_once_with("http://127.0.0.1:4321/?c=code1")

    def test_toggle_autostart(self):
        sh = self.make()
        with mock.patch.object(autostart, "supported", return_value=True), \
                mock.patch.object(autostart, "is_enabled", return_value=False), \
                mock.patch.object(autostart, "set_enabled") as set_enabled:
            sh._toggle_autostart()
        set_enabled.assert_called_once_with(True, data_dir=sh.data_dir)
        with mock.patch.object(autostart, "supported", return_value=True), \
                mock.patch.object(autostart, "is_enabled", return_value=True), \
                mock.patch.object(autostart, "set_enabled",
                                  side_effect=autostart.AutostartError("无法关闭")), \
                mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""}):
            sh._toggle_autostart()
        self.assertEqual(sh.tray.notes, [("无法更改开机自动启动", "无法关闭")])

    def test_toggle_autostart_is_off_in_demo_mode(self):
        sh = self.make(demo=True)
        with mock.patch.object(autostart, "set_enabled") as set_enabled:
            sh._toggle_autostart()
        set_enabled.assert_not_called()

    def test_restart_backend(self):
        b = FakeBackend("ready", summary())
        sh = self.make(b)
        sh.poll()
        calls = []
        b.stop = lambda: calls.append("stop") or setattr(b, "state", "stopped")
        b.start = lambda: calls.append("start") or setattr(b, "state", "ready")
        sh._restart_backend()
        self.assertEqual(calls, ["stop", "start"])
        self.assertEqual(sh._summary, None)  # cleared until the next poll
        with sh._backend_ops:
            sh._restart_backend()  # a restart already in progress: ignored
        self.assertEqual(calls, ["stop", "start"])

    def test_deliver(self):
        sh = self.make()
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: "1"}):
            self.assertFalse(sh.deliver("t", "b"))
        self.assertEqual(sh.tray.notes, [])
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""}):
            self.assertTrue(sh.deliver("t", "b"))
            sh.tray.notify_result = False
            with mock.patch.object(core.sys, "platform", "win32"):
                self.assertFalse(sh.deliver("t2", "b2"))
        self.assertEqual(sh.tray.notes, [("t", "b"), ("t2", "b2")])

    def test_demo_copy_looks_for_its_own_window_title(self):
        sh = self.make(FakeBackend("ready", summary()), demo=True)
        self.assertEqual(sh.window_title(), APP_NAME + "（演示数据）")
        self.assertEqual(self.make().window_title(), APP_NAME)
        sh._open_panel()
        self.assertEqual(self.open_kw[-1]["title"], APP_NAME + "（演示数据）")

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_signals_ignored_at_start_stay_ignored(self):
        # nohup ignores SIGHUP so the app outlives its terminal; the shell must keep that.
        sh = self.make()
        saved = {sig: signal.getsignal(sig) for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)}
        try:
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            old = sh._install_signals()
            self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
            self.assertIs(signal.getsignal(signal.SIGINT), signal.SIG_IGN)
            self.assertEqual(set(old), {signal.SIGTERM})
            self.assertTrue(callable(signal.getsignal(signal.SIGTERM)))
            sh._restore_signals(old)
            self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)
            # Not ignored: taken over, so a hang-up quits the app cleanly.
            signal.signal(signal.SIGHUP, signal.SIG_DFL)
            old = sh._install_signals()
            self.assertIn(signal.SIGHUP, old)
            sh._restore_signals(old)
            self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_DFL)
        finally:
            for sig, handler in saved.items():
                signal.signal(sig, handler)

    def test_quit_stops_the_tray(self):
        sh = self.make()
        sh.quit()
        self.assertTrue(sh.tray.stopped.is_set())
        sh.quit()  # twice is fine

    def test_quit_tells_what_was_held_back(self):
        """The collector holds back what it sums up. When the panel is closed, the tray still has to be there."""
        b, seen = FakeBackend("ready", summary()), []
        sh = self.make(b)
        sh.notifier.send("请求等得太久", "一")  # in the queue of the notifier for less than two seconds
        b.collector = mock.Mock()
        b.collector.last_words.side_effect = lambda: seen.append(sh.notifier.send("10 分钟里 3 件事", "二"))
        sh.tray.notify = lambda title, body: seen.append((title, sh.tray.stopped.is_set())) or True
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""}):
            sh.quit()
            sh.quit()
        self.assertEqual(seen, [True, ("请求等得太久", False), ("10 分钟里 3 件事", False)])
        b.collector.last_words.side_effect = RuntimeError("no database")
        other = self.make(b)
        with self.assertLogs("scpanel.desktop", "ERROR"):
            other.quit()
        self.assertTrue(other.tray.stopped.is_set())

    def test_headless_tray(self):
        sh = self.make(FakeBackend("ready", summary()))
        tray = core.HeadlessTray(sh)
        self.assertEqual(tray.name, "headless")
        tray.refresh()
        self.assertEqual(tray.title, sh.title())
        t = threading.Thread(target=tray.run)
        t.start()
        tray.stop()
        t.join(5)
        self.assertFalse(t.is_alive())
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: "1"}):
            self.assertFalse(tray.notify("t", "b"))

    def test_platform_notify(self):
        with mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""}):
            with mock.patch("scpanel.notify.Notifier.send", return_value=True) as send:
                self.assertTrue(core.platform_notify("t", "b", "icon.png", platform="win32"))
            send.assert_called_once_with("t", "b")
            fake_linux = mock.Mock()
            fake_linux.send_notification.return_value = True
            with mock.patch.dict("sys.modules", {"scpanel.desktop.linux": fake_linux}):
                with mock.patch.object(desktop_pkg, "linux", fake_linux,
                                       create=True):
                    self.assertTrue(core.platform_notify("t", "b", "icon.png", platform="linux"))
            fake_linux.send_notification.assert_called_once_with("t", "b", "icon.png")

    def test_create_tray_falls_back_to_headless(self):
        sh = self.make()
        self.assertEqual(core.create_tray(sh, platform="darwin").name, "headless")
        broken = mock.Mock()
        broken.create_tray.side_effect = OSError("no shell32")
        with mock.patch.dict("sys.modules", {"scpanel.desktop.win32": broken}), \
                mock.patch.object(desktop_pkg, "win32", broken, create=True):
            self.assertEqual(core.create_tray(sh, platform="win32").name, "headless")
        none = mock.Mock()
        none.create_tray.return_value = None
        with mock.patch.dict("sys.modules", {"scpanel.desktop.linux": none}), \
                mock.patch.object(desktop_pkg, "linux", none, create=True):
            self.assertEqual(core.create_tray(sh, platform="linux").name, "headless")
        real = mock.Mock()
        real.create_tray.return_value = FakeTray(sh)
        with mock.patch.dict("sys.modules", {"scpanel.desktop.linux": real}), \
                mock.patch.object(desktop_pkg, "linux", real, create=True):
            self.assertEqual(core.create_tray(sh, platform="linux").name, "fake")


# ------------------------------------------------------------------- notifier

class NotifierTests(unittest.TestCase):
    def test_batch(self):
        items = [("t%d" % i, "b%d" % i) for i in range(7)]
        self.assertEqual(notifier.batch([]), [])
        self.assertEqual(notifier.batch(items[:4]), items[:4])
        merged = notifier.batch(items[:5])
        self.assertEqual(merged[:3], items[:3])
        self.assertEqual(merged[3], ("另有 2 条新事件", "打开面板查看事件列表"))
        self.assertEqual(notifier.batch(items)[3][0], "另有 4 条新事件")
        self.assertEqual(len(notifier.batch(items)), 4)

    def test_send_queues_and_flush_delivers(self):
        got = []
        n = notifier.ShellNotifier(lambda t, b: got.append((t, b)), start=False)
        self.assertEqual(n.method(), "desktop-shell")
        self.assertTrue(n.send("任务已完成", "a"))
        self.assertEqual(got, [])
        self.assertEqual(n.flush(), [("任务已完成", "a")])
        self.assertEqual(got, [("任务已完成", "a")])
        self.assertEqual(n.flush(), [])
        for i in range(6):
            n.send("t%d" % i, "b")
        self.assertEqual([t for t, _ in n.flush()], ["t0", "t1", "t2", "另有 3 条新事件"])
        n.close()
        self.assertFalse(n.send("late", "x"))

    def test_delivery_errors_do_not_stop_the_batch(self):
        got = []

        def deliver(t, b):
            if t == "bad":
                raise RuntimeError("tray gone")
            got.append(t)

        n = notifier.ShellNotifier(deliver, start=False)
        n.send("bad", "")
        n.send("good", "")
        n.flush()
        self.assertEqual(got, ["good"])

    def test_background_thread(self):
        got = []
        done = threading.Event()

        def deliver(t, b):
            got.append(t)
            done.set()

        n = notifier.ShellNotifier(deliver, interval=0.05)
        try:
            n.send("x", "y")
            self.assertTrue(done.wait(5))
        finally:
            n.close()
        self.assertEqual(got, ["x"])
        n2 = notifier.ShellNotifier(lambda t, b: got.append(t), interval=30)
        n2.send("dropped", "")
        n2.close()
        self.assertEqual(n2.pending(), 0)
        self.assertNotIn("dropped", got)


# --------------------------------------------------------------------- window

class FindBrowserTests(unittest.TestCase):
    WIN_ENV = {"ProgramFiles(x86)": r"C:\Program Files (x86)", "ProgramFiles": r"C:\Program Files",
               "LOCALAPPDATA": r"C:\Users\u\AppData\Local"}

    def test_windows_edge_first(self):
        files = {r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Google\Chrome\Application\chrome.exe"}
        b = window.find_browser("win32", self.WIN_ENV, isfile=files.__contains__, registry=lambda e: None)
        edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        self.assertEqual(b, window.Browser("edge", edge, False))

    def test_windows_chrome_per_user_and_registry(self):
        files = {r"C:\Users\u\AppData\Local\Google\Chrome\Application\chrome.exe"}
        b = window.find_browser("win32", self.WIN_ENV, isfile=files.__contains__, registry=lambda e: None)
        self.assertEqual((b.name, b.confined), ("chrome", False))
        # Edge registered under App Paths only (installed somewhere unusual).
        files = {r"D:\Edge\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe"}
        reg = {"msedge.exe": r"D:\Edge\msedge.exe"}
        b = window.find_browser("win32", self.WIN_ENV, isfile=files.__contains__, registry=reg.get)
        self.assertEqual(b.exe, r"D:\Edge\msedge.exe")
        # A registry entry that points at a missing file is skipped.
        b = window.find_browser("win32", {}, isfile=lambda p: False, registry={"brave.exe": r"X:\b.exe"}.get)
        self.assertIsNone(b)
        files = {r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"}
        b = window.find_browser("win32", self.WIN_ENV, isfile=files.__contains__, registry=lambda e: None)
        self.assertEqual(b.name, "brave")

    def test_windows_registry_lookup_off_windows(self):
        if os.name != "nt":
            self.assertIsNone(window._registry_app_path("msedge.exe"))

    def which(self, found):
        def which(cmd, path=None):
            return found.get(cmd)
        return which

    def test_linux_order_and_plain_install(self):
        found = {"chromium": "/usr/bin/chromium", "microsoft-edge": "/usr/bin/microsoft-edge"}
        b = window.find_browser("linux", {"PATH": "/usr/bin"}, which=self.which(found),
                                realpath=lambda p: p, head=lambda p: b"\x7fELF")
        self.assertEqual(b, window.Browser("chromium", "/usr/bin/chromium", False))
        found["google-chrome-stable"] = "/usr/bin/google-chrome-stable"
        b = window.find_browser("linux", {}, which=self.which(found),
                                realpath=lambda p: "/opt/google/chrome/chrome",
                                head=lambda p: b"#!/bin/bash\nexec /opt/google/chrome/chrome")
        self.assertEqual((b.name, b.confined), ("chrome", False))
        self.assertIsNone(window.find_browser("linux", {}, which=self.which({})))

    def test_linux_confined_browsers(self):
        cases = [
            ({"chromium": "/snap/bin/chromium"}, lambda p: "/usr/bin/snap", b""),
            ({"chromium": "/usr/local/bin/chromium"},
             lambda p: "/snap/chromium/current/usr/lib/chromium", b""),
            ({"com.google.Chrome": "/var/lib/flatpak/exports/bin/com.google.Chrome"},
             lambda p: p, b"#!/bin/sh"),
            ({"chromium-browser": "/usr/bin/chromium-browser"}, lambda p: p,
             b"#!/bin/sh\nexec /snap/bin/chromium \"$@\"\n"),
        ]
        for found, realpath, head in cases:
            b = window.find_browser("linux", {}, which=self.which(found), realpath=realpath,
                                    head=lambda p, h=head: h)
            self.assertTrue(b.confined, found)

    def test_macos(self):
        exe = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
        b = window.find_browser("darwin", {"HOME": "/opt/home/u"}, isfile=lambda p: p == exe)
        self.assertEqual(b, window.Browser("edge", exe, False))
        user = "/opt/home/u/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        b = window.find_browser("darwin", {"HOME": "/opt/home/u"}, isfile=lambda p: p == user)
        self.assertEqual(b.exe, user)

    def test_app_command(self):
        b = window.Browser("edge", r"C:\Edge\msedge.exe", False)
        self.assertEqual(window.app_command(b, "http://127.0.0.1:1/?c=x", r"C:\data\webview"), [
            r"C:\Edge\msedge.exe", "--app=http://127.0.0.1:1/?c=x", r"--user-data-dir=C:\data\webview",
            "--no-first-run", "--no-default-browser-check", "--window-size=1280,860"])
        snap = window.Browser("chromium", "/snap/bin/chromium", True)
        cmd = window.app_command(snap, "http://127.0.0.1:1/?c=x", "/home/u/.local/share/scpanel/webview")
        self.assertFalse(any(a.startswith("--user-data-dir") for a in cmd))
        self.assertEqual(cmd[:2], ["/snap/bin/chromium", "--app=http://127.0.0.1:1/?c=x"])


class OpenWindowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = os.path.join(self.tmp.name, "webview")
        self.fallback = []

    def open(self, **kw):
        kw.setdefault("fallback", self.fallback.append)
        kw.setdefault("focus", lambda title, pids, hwnds=frozenset(): False)
        return window.open_app_window("http://127.0.0.1:9/?c=x", self.profile, **kw)

    def test_focus_existing_window(self):
        seen = []
        popen = mock.Mock()
        owned = window.BrowserProcesses()
        owned.add(4242)
        how = self.open(focus=lambda t, pids, hwnds=frozenset(): seen.append((t, pids)) or True, popen=popen,
                        owned=owned)
        self.assertEqual(how, "focused")
        self.assertEqual(seen, [(APP_NAME, frozenset({4242}))])
        popen.assert_not_called()
        how = self.open(focus=lambda t, pids, hwnds=frozenset(): seen.append((t, pids)) or True, popen=popen,
                        owned=owned, title=APP_NAME + "（演示数据）")
        self.assertEqual(how, "focused")
        self.assertEqual(seen[-1], (APP_NAME + "（演示数据）", frozenset({4242})))
        how = self.open(focus_existing=False, focus=mock.Mock(side_effect=AssertionError),
                        find=lambda: None, owned=owned)
        self.assertEqual(how, "default-browser")

    def test_window_handed_to_a_running_browser_is_remembered(self):
        # The browser from an earlier run still holds the profile: the process started now
        # hands the URL over and exits, so its PID says nothing. The new window is learned by
        # comparing the panel windows before and after, and raised by its handle next time.
        owned = window.BrowserProcesses()
        stale, new = 0x111, 0x222
        listings = [frozenset({stale}), frozenset({stale}), frozenset({stale, new})]
        window._learn_windows(owned, APP_NAME, frozenset({stale}), lambda title: listings.pop(0),
                              seconds=5, interval=1, sleep=lambda _s: None)
        self.assertEqual(owned.windows(), frozenset({new}))
        self.assertEqual(owned.pids(), frozenset())
        seen = []
        how = self.open(focus=lambda t, pids, hwnds=frozenset(): seen.append((pids, hwnds)) or True,
                        owned=owned, popen=mock.Mock(side_effect=AssertionError))
        self.assertEqual(how, "focused")
        self.assertEqual(seen, [(frozenset(), frozenset({new}))])
        # Nothing new within the time limit: nothing is learned (no stale window either).
        other = window.BrowserProcesses()
        window._learn_windows(other, APP_NAME, frozenset({stale}), lambda title: frozenset({stale}),
                              seconds=2, interval=1, sleep=lambda _s: None)
        self.assertEqual(other.windows(), frozenset())

    def test_new_port_forgets_the_old_windows(self):
        owned = window.BrowserProcesses()
        owned.add(4242)
        owned.add_windows({0x10})
        how = self.open(focus_existing=False, focus=mock.Mock(side_effect=AssertionError),
                        find=lambda: None, owned=owned)
        self.assertEqual(how, "default-browser")
        self.assertEqual((owned.pids(), owned.windows()), (frozenset(), frozenset()))

    def test_no_focus_without_a_browser_of_this_copy(self):
        # No browser started by this copy is running: whatever windows exist belong to
        # someone else (another copy, an ordinary browser window), so open a new one.
        focus = mock.Mock(side_effect=AssertionError("must not look"))
        self.assertEqual(self.open(focus=focus, find=lambda: None), "default-browser")
        self.assertEqual(self.open(focus=focus, find=lambda: None,
                                   owned=window.BrowserProcesses()), "default-browser")
        focus.assert_not_called()

    def test_browser_process_is_tracked_while_it_runs(self):
        owned = window.BrowserProcesses()
        exit_now = threading.Event()
        proc = mock.Mock()
        proc.pid = 777
        proc.wait.side_effect = lambda: exit_now.wait(10) and 0
        browser = window.Browser("edge", "/x/msedge", False)
        self.assertEqual(self.open(find=lambda: browser, popen=mock.Mock(return_value=proc),
                                   owned=owned), "edge")
        self.assertEqual(owned.pids(), frozenset({777}))
        seen = []
        self.assertEqual(self.open(focus=lambda t, pids, hwnds=frozenset(): seen.append(pids) or True, owned=owned),
                         "focused")
        self.assertEqual(seen, [frozenset({777})])
        exit_now.set()  # the browser quits: its PID no longer counts as ours
        deadline = time.time() + 5
        while owned.pids() and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(owned.pids(), frozenset())

    def test_starts_the_browser_detached(self):
        proc = mock.Mock()
        proc.wait.return_value = 0
        popen = mock.Mock(return_value=proc)
        browser = window.Browser("chrome", "/opt/chrome", False)
        how = self.open(find=lambda: browser, popen=popen)
        self.assertEqual(how, "chrome")
        args, kwargs = popen.call_args
        self.assertEqual(args[0], window.app_command(browser, "http://127.0.0.1:9/?c=x", self.profile))
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
        self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
        self.assertTrue(kwargs["close_fds"])
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"],
                             window.DETACHED_PROCESS | window.CREATE_NEW_PROCESS_GROUP)
        else:
            self.assertTrue(kwargs["start_new_session"])
        self.assertTrue(os.path.isdir(self.profile))
        self.assertEqual(self.fallback, [])

    def test_falls_back_to_the_default_browser(self):
        self.assertEqual(self.open(find=lambda: None), "default-browser")
        popen = mock.Mock(side_effect=OSError("not executable"))
        self.assertEqual(self.open(find=lambda: window.Browser("edge", "/x", False), popen=popen),
                         "default-browser")
        self.assertEqual(self.fallback, ["http://127.0.0.1:9/?c=x"] * 2)

    def test_focus_errors_are_not_fatal(self):
        how = self.open(focus=mock.Mock(side_effect=OSError("EnumWindows")), find=lambda: None)
        self.assertEqual(how, "default-browser")

    def test_no_focus_lookup_off_windows(self):
        if os.name != "nt":
            self.assertFalse(window._focus_window(APP_NAME, frozenset({1})))


# ------------------------------------------------------------------ autostart

class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}
        self.approved = None  # StartupApproved\Run values, when that key exists
        self.open_keys = 0

    def _values(self, key):
        return self.values if key == "run" else self.approved

    def OpenKey(self, root, sub, reserved=0, access=0):
        if root == self.HKEY_CURRENT_USER and sub == autostart.RUN_KEY:
            self.open_keys += 1
            return "run"
        if root == self.HKEY_CURRENT_USER and sub == autostart.STARTUP_APPROVED_KEY \
                and self.approved is not None:
            self.open_keys += 1
            return "approved"
        raise FileNotFoundError(sub)

    def CreateKeyEx(self, root, sub, reserved=0, access=0):
        return self.OpenKey(root, sub)

    def CloseKey(self, key):
        self.open_keys -= 1

    def QueryValueEx(self, key, name):
        values = self._values(key)
        if name not in values:
            raise FileNotFoundError(name)
        return values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self._values(key)[name] = value

    def DeleteValue(self, key, name):
        values = self._values(key)
        if name not in values:
            raise FileNotFoundError(name)
        del values[name]


class AutostartTests(unittest.TestCase):
    def test_supported(self):
        self.assertTrue(autostart.supported(False, "win32"))
        self.assertTrue(autostart.supported(False, "linux"))
        self.assertFalse(autostart.supported(True, "linux"))
        self.assertFalse(autostart.supported(False, "darwin"))

    def test_launch_command(self):
        exe = r"C:\A\SLAI Panel.exe"
        self.assertEqual(autostart.launch_command("win32", {}, frozen=True, executable=exe),
                         [exe, "--background"])
        launcher = "/home/u/.local/bin/slai-panel"
        self.assertEqual(autostart.launch_command("linux", {"SCPANEL_LAUNCHER": launcher},
                                                  frozen=False, executable="/usr/bin/python3"),
                         [launcher, "app", "--background"])
        self.assertEqual(autostart.launch_command("linux", {}, frozen=False, executable="/usr/bin/python3",
                                                  data_dir="/srv/panel"),
                         ["/usr/bin/python3", "-m", "scpanel", "app", "--background",
                          "--data-dir", "/srv/panel"])
        cmd = autostart.launch_command("win32", {}, frozen=False, executable=r"C:\Py\python.exe",
                                       isfile=lambda p: p == r"C:\Py\pythonw.exe")
        self.assertEqual(cmd[:2], [r"C:\Py\pythonw.exe", "-c"])
        self.assertIn("sys.path.insert(0,%r)" % autostart.package_parent(), cmd[2])
        self.assertIn("main(['app', '--background'])", cmd[2])
        cmd = autostart.launch_command("win32", {}, frozen=False, executable=r"C:\Py\python.exe",
                                       isfile=lambda p: False)
        self.assertEqual(cmd[0], r"C:\Py\python.exe")
        self.assertTrue(os.path.isdir(os.path.join(autostart.package_parent(), "scpanel")))

    def test_frozen_windows_command_uses_the_windowed_program(self):
        from scpanel.__main__ import COMMANDS, parse_args
        entry_app = EntryPointTests().load("entry_app")
        app_exe = r"C:\A\SLAI Panel.exe"
        cli_exe = r"C:\A\scpanel.exe"
        here = lambda p: p == app_exe  # noqa: E731
        # Started from the console program, the entry still names the windowed one, in the
        # same form as the installer's Run value.
        cmd = autostart.launch_command("win32", {}, frozen=True, executable=cli_exe, isfile=here)
        self.assertEqual(cmd, [app_exe, "--background"])
        self.assertEqual(subprocess.list2cmdline(cmd), '"C:\\A\\SLAI Panel.exe" --background')
        cmd = autostart.launch_command("win32", {}, frozen=True, executable=cli_exe, isfile=here,
                                       data_dir=r"D:\panel data")
        self.assertEqual(cmd, [app_exe, "--background", "--data-dir", r"D:\panel data"])
        # The windowed program itself (any letter case), with or without the file check.
        for exe in (app_exe, r"C:\A\slai panel.EXE"):
            self.assertEqual(autostart.launch_command("win32", {}, frozen=True, executable=exe,
                                                      isfile=lambda p: False), [exe, "--background"])
        # A console program with no windowed one beside it names the command explicitly.
        cmd = autostart.launch_command("win32", {}, frozen=True, executable=cli_exe,
                                       isfile=lambda p: False)
        self.assertEqual(cmd, [cli_exe, "app", "--background"])
        a = parse_args(cmd[1:])  # what entry_cli does with it at sign-in
        self.assertEqual((a.cmd, a.background), ("app", True))
        a = parse_args(entry_app.app_argv([app_exe, "--background"][1:], COMMANDS))
        self.assertEqual((a.cmd, a.background), ("app", True))
        # Linux has only one frozen program, which adds "app" by itself.
        self.assertEqual(autostart.launch_command("linux", {}, frozen=True, executable="/b/slai-panel"),
                         ["/b/slai-panel", "--background"])

    def test_windows_script_runs(self):
        # The -c script really starts the app (here: its argument parsing via --help).
        cmd = autostart.launch_command("win32", {}, frozen=False, executable="python", isfile=lambda p: False)
        script = cmd[2].replace("['app', '--background']", "['version']")
        out = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60,
                             cwd=tempfile.gettempdir())
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(out.stdout.decode("utf-8", "replace").startswith("scpanel "))

    def test_exec_escaping(self):
        self.assertEqual(autostart.exec_argument("/usr/bin/python3"), "/usr/bin/python3")
        self.assertEqual(autostart.exec_argument("--background"), "--background")
        self.assertEqual(autostart.exec_argument("/home/u/My Apps/x"), '"/home/u/My Apps/x"')
        self.assertEqual(autostart.exec_argument('a"b'), '"a\\"b"')
        self.assertEqual(autostart.exec_argument("$HOME"), '"\\$HOME"')
        self.assertEqual(autostart.exec_argument("a`b"), '"a\\`b"')
        self.assertEqual(autostart.exec_argument("100%"), "100%%")
        self.assertEqual(autostart.exec_argument(""), '""')
        # One literal backslash becomes four in the file: quoting, then string escaping.
        self.assertEqual(autostart.exec_line(["/x/a\\b"]), '"/x/a\\\\\\\\b"')
        self.assertEqual(autostart.exec_line(["/usr/bin/python3", "-m", "scpanel", "app", "--background"]),
                         "/usr/bin/python3 -m scpanel app --background")

    def test_desktop_entry(self):
        text = autostart.desktop_entry(["/opt/My Panel/slai-panel", "--background"], workdir="/src",
                                       icon="/i.png")
        lines = text.splitlines()
        self.assertEqual(lines[0], "[Desktop Entry]")
        self.assertIn("Type=Application", lines)
        self.assertIn("Name=" + APP_NAME, lines)
        self.assertIn('Exec="/opt/My Panel/slai-panel" --background', lines)
        self.assertIn("X-GNOME-Autostart-enabled=true", lines)
        self.assertIn("Terminal=false", lines)
        self.assertIn("Path=/src", lines)
        self.assertIn("Icon=/i.png", lines)
        self.assertNotIn("Path=", autostart.desktop_entry(["x"]))

    def test_linux_on_off(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d}
            path = os.path.join(d, "autostart", "slai-panel.desktop")
            self.assertEqual(autostart.autostart_path(env), path)
            self.assertFalse(autostart.is_enabled("linux", env))
            autostart.set_enabled(True, "linux", env, frozen=False)
            self.assertTrue(autostart.is_enabled("linux", env))
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
            cmd = autostart.launch_command("linux", env, frozen=False)
            self.assertIn("Exec=" + autostart.exec_line(cmd), text)
            self.assertIn("Path=" + autostart._string_value(autostart.package_parent()), text)
            with open(path, "a", encoding="utf-8") as f:
                f.write("Hidden=true\n")
            self.assertFalse(autostart.is_enabled("linux", env))
            autostart.set_enabled(False, "linux", env)
            self.assertFalse(os.path.exists(path))
            autostart.set_enabled(False, "linux", env)  # already off

    def test_linux_launcher_entry(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"XDG_CONFIG_HOME": d, "SCPANEL_LAUNCHER": "/home/u/.local/bin/slai-panel"}
            autostart.set_enabled(True, "linux", env, frozen=False)
            with open(autostart.autostart_path(env), "r", encoding="utf-8") as f:
                text = f.read()
            self.assertIn("Exec=/home/u/.local/bin/slai-panel app --background\n", text)
            self.assertIn("Icon=slai-panel\n", text)
            self.assertNotIn("Path=", text)

    def test_linux_errors(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = os.path.join(d, "file")
            with open(blocker, "w", encoding="utf-8") as f:
                f.write("x")
            with self.assertRaises(autostart.AutostartError):
                autostart.set_enabled(True, "linux", {"XDG_CONFIG_HOME": blocker}, frozen=False)

    def test_windows_on_off(self):
        reg = FakeWinreg()
        self.assertFalse(autostart.is_enabled("win32", reg=reg))
        autostart.set_enabled(True, "win32", {}, reg=reg, frozen=True)
        value = reg.values[autostart.RUN_VALUE]
        self.assertEqual(value, subprocess.list2cmdline(autostart.launch_command("win32", {}, frozen=True)))
        self.assertTrue(value.endswith(" --background"))
        self.assertTrue(autostart.is_enabled("win32", reg=reg))
        autostart.set_enabled(False, "win32", {}, reg=reg)
        self.assertNotIn(autostart.RUN_VALUE, reg.values)
        autostart.set_enabled(False, "win32", {}, reg=reg)
        self.assertFalse(autostart.is_enabled("win32", reg=reg))
        self.assertEqual(reg.open_keys, 0)
        # The value name matches the one the installer writes; a path with spaces is quoted.
        self.assertEqual(autostart.RUN_VALUE, "SLAI Panel")
        cmd = autostart.launch_command("win32", {}, frozen=True,
                                       executable=r"C:\Program Files\SLAI Panel\SLAI Panel.exe")
        self.assertEqual(subprocess.list2cmdline(cmd),
                         '"C:\\Program Files\\SLAI Panel\\SLAI Panel.exe" --background')

    def test_windows_registry_through_module_hook(self):
        reg = FakeWinreg()
        with mock.patch.object(autostart, "_winreg", return_value=reg):
            autostart.set_enabled(True, "win32", {}, frozen=True)
            self.assertTrue(autostart.is_enabled("win32"))
        broken = FakeWinreg()
        broken.CreateKeyEx = mock.Mock(side_effect=PermissionError(5, "Access is denied"))
        with self.assertRaises(autostart.AutostartError) as cm:
            autostart.set_enabled(True, "win32", {}, reg=broken, frozen=True)
        self.assertIn("Access is denied", str(cm.exception))

    def test_unsupported_platform(self):
        with self.assertRaises(autostart.AutostartError):
            autostart.set_enabled(True, "darwin", {})
        self.assertFalse(autostart.is_enabled("darwin"))
        with self.assertRaises(autostart.AutostartError):
            autostart.refresh("darwin", {})

    def test_exec_parses_back(self):
        for cmd in (["/opt/My Panel/slai-panel", "--background", "--data-dir",
                     "/x/a\\b c$d`e\"f'g%h\tz"],
                    ["/usr/bin/python3", "-m", "scpanel", "app", "--background"],
                    ["/a", "", "100%"]):
            self.assertEqual(autostart.parse_exec(autostart.exec_line(cmd)), cmd)
        self.assertEqual(autostart.parse_exec("/usr/bin/x %U --y 100%%"), ["/usr/bin/x", "--y", "100%"])
        with self.assertRaises(ValueError):
            autostart.parse_exec('"/no/end')

    def test_windows_command_parses_back(self):
        script = autostart.launch_command("win32", {}, frozen=False, executable=r"C:\Py\python.exe",
                                          isfile=lambda p: True, data_dir="C:\\x y\\'q\\")
        for cmd in ([r"C:\Program Files\SLAI Panel\SLAI Panel.exe", "--background", "--data-dir",
                     r"D:\my data"], script, ["C:\\a.exe", "", 'a"b', "tr\\", 'x\\"y', " "]):
            self.assertEqual(autostart.split_windows_command(subprocess.list2cmdline(cmd)), cmd)
        self.assertEqual(autostart.data_dir_argument(script), "C:\\x y\\'q\\")
        self.assertEqual(autostart.data_dir_argument(["x", "--data-dir=/d"]), "/d")
        self.assertIsNone(autostart.data_dir_argument(["x", "--background"]))
        self.assertIsNone(autostart.data_dir_argument(["x", "-c", "not python ("]))

    def write_entry(self, env, cmd, extra=""):
        path = autostart.autostart_path(env)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(autostart.desktop_entry(cmd) + extra)
        return path

    def read(self, path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    def test_linux_refresh(self):
        with tempfile.TemporaryDirectory() as d:
            launcher = os.path.join(d, "bin", "slai-panel")
            os.makedirs(os.path.dirname(launcher))
            with open(launcher, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(launcher, 0o755)
            env = {"XDG_CONFIG_HOME": os.path.join(d, "config"), "SCPANEL_LAUNCHER": launcher}
            path = autostart.autostart_path(env)
            # No login item: nothing is created.
            self.assertEqual(autostart.refresh("linux", env, frozen=False), "missing")
            self.assertFalse(os.path.exists(path))
            # The program still exists (a normal update): the entry is left as it is.
            self.write_entry(env, [launcher, "app", "--background", "--data-dir", "/custom"])
            before = self.read(path)
            self.assertEqual(autostart.refresh("linux", env, frozen=False), "current")
            self.assertEqual(self.read(path), before)
            # A binary install was replaced by a source install: the bundle is gone. The entry
            # is rewritten for this installation and keeps its data directory.
            gone = os.path.join(d, "bundle", "slai panel")
            self.write_entry(env, [gone, "--background", "--data-dir", "/srv/my panel"])
            self.assertEqual(autostart.refresh("linux", env, frozen=False), "updated")
            text = self.read(path)
            self.assertIn("Exec=" + autostart.exec_line(
                [launcher, "app", "--background", "--data-dir", "/srv/my panel"]) + "\n", text)
            self.assertTrue(autostart.is_enabled("linux", env))
            # Without a data directory none is added, whatever this process uses.
            self.write_entry(env, [gone, "--background"])
            self.assertEqual(autostart.refresh("linux", env, frozen=False), "updated")
            self.assertIn("Exec=%s\n" % autostart.exec_line([launcher, "app", "--background"]),
                          self.read(path))
            # Switched off by the user, in either way desktops do it: left alone, still off.
            for off in ("Hidden=true\n", "X-GNOME-Autostart-enabled = false\n"):
                text = autostart.desktop_entry([gone, "--background"]).replace(
                    "X-GNOME-Autostart-enabled=true\n", "") + off
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(autostart.refresh("linux", env, frozen=False), "disabled")
                self.assertEqual(self.read(path), text)
                self.assertFalse(autostart.is_enabled("linux", env))
            # An entry nobody can start (no Exec, broken quoting) is repaired.
            for broken in ("[Desktop Entry]\nType=Application\n",
                           '[Desktop Entry]\nExec="/x/unterminated\n'):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(broken)
                self.assertEqual(autostart.refresh("linux", env, frozen=False), "updated")
                self.assertIn("Exec=%s\n" % autostart.exec_line([launcher, "app", "--background"]),
                              self.read(path))

    def test_linux_refresh_moves_a_checkout_entry_to_the_install(self):
        # An item written while running from a clone starts the interpreter, which always
        # exists. Once an installed copy runs refresh (install.sh does), the item must name the
        # installed launcher: the clone may be deleted next.
        with tempfile.TemporaryDirectory() as d:
            launcher = os.path.join(d, "bin", "slai-panel")
            os.makedirs(os.path.dirname(launcher))
            with open(launcher, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\n")
            os.chmod(launcher, 0o755)
            clone = os.path.join(d, "clone")
            os.makedirs(os.path.join(clone, "scpanel"))
            with open(os.path.join(clone, "scpanel", "__init__.py"), "w", encoding="utf-8") as f:
                f.write("")
            checkout_env = {"XDG_CONFIG_HOME": os.path.join(d, "config")}
            installed_env = dict(checkout_env, SCPANEL_LAUNCHER=launcher)
            path = autostart.autostart_path(checkout_env)
            source_cmd = [sys.executable, "-m", "scpanel", "app", "--background", "--data-dir", "/x"]

            def write_source_entry(extra=""):
                text = autostart.desktop_entry(source_cmd).replace(
                    "[Desktop Entry]\n",
                    "[Desktop Entry]\nPath=%s\n" % autostart._string_value(clone)) + extra
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                return text

            os.makedirs(os.path.dirname(path))
            # Refreshed from the checkout itself while it exists: left alone.
            before = write_source_entry()
            self.assertEqual(autostart.refresh("linux", checkout_env, frozen=False), "current")
            self.assertEqual(self.read(path), before)
            # Refreshed from an installed copy: moved to the launcher, keeping --data-dir.
            self.assertEqual(autostart.refresh("linux", installed_env, frozen=False), "updated")
            text = self.read(path)
            self.assertIn("Exec=" + autostart.exec_line(
                [launcher, "app", "--background", "--data-dir", "/x"]) + "\n", text)
            self.assertNotIn("Path=", text)
            self.assertEqual(autostart.refresh("linux", installed_env, frozen=False), "current")
            # Switched off by the user: still left alone, even from an installed copy.
            before = write_source_entry("Hidden=true\n")
            self.assertEqual(autostart.refresh("linux", installed_env, frozen=False), "disabled")
            self.assertEqual(self.read(path), before)
            # The checkout was deleted: stale even when refreshed from another checkout.
            write_source_entry()
            shutil.rmtree(clone)
            self.assertEqual(autostart.refresh("linux", checkout_env, frozen=False), "updated")
            self.assertNotIn("Path=" + clone, self.read(path))

    def test_windows_source_entry_counts_as_stale_for_the_bundle(self):
        script = ("import sys;sys.path.insert(0,%r);from scpanel.__main__ import main;"
                  "sys.exit(main(%r))" % ("C:\\src\\slai", ["app", "--background"]))
        argv = [r"C:\Py\pythonw.exe", "-c", script]
        self.assertTrue(autostart._runs_from_source(argv, None))
        self.assertEqual(autostart._source_tree(argv, None), "C:\\src\\slai")
        self.assertTrue(autostart._stale_source_entry(argv, None, {}, True))
        self.assertFalse(autostart._runs_from_source([r"C:\A\SLAI Panel.exe", "--background"], None))

    def test_windows_refresh(self):
        reg = FakeWinreg()
        self.assertEqual(autostart.refresh("win32", {}, reg=reg, frozen=True), "missing")
        self.assertEqual(reg.values, {})
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "SLAI Panel.exe")
            with open(exe, "w", encoding="utf-8") as f:
                f.write("")
            os.chmod(exe, 0o755)
            value = subprocess.list2cmdline([exe, "--background", "--data-dir", r"D:\x y"])
            reg.values[autostart.RUN_VALUE] = value
            self.assertEqual(autostart.refresh("win32", {}, reg=reg, frozen=True), "current")
            self.assertEqual(reg.values[autostart.RUN_VALUE], value)
        # The program is gone: rewritten for the running copy, keeping --data-dir.
        with mock.patch.object(autostart, "launch_command",
                               side_effect=lambda *a, **kw: [r"C:\New\SLAI Panel.exe", "--background"]
                               + (["--data-dir", kw["data_dir"]] if kw.get("data_dir") else [])):
            self.assertEqual(autostart.refresh("win32", {}, reg=reg, frozen=True), "updated")
            self.assertEqual(reg.values[autostart.RUN_VALUE],
                             '"C:\\New\\SLAI Panel.exe" --background --data-dir "D:\\x y"')
            # Switched off in Task Manager (StartupApproved): left alone.
            stale = '"C:\\Old\\SLAI Panel.exe" --background'
            reg.values[autostart.RUN_VALUE] = stale
            reg.approved = {autostart.RUN_VALUE: b"\x03\x00\x00\x00" + b"\x00" * 8}
            self.assertEqual(autostart.refresh("win32", {}, reg=reg, frozen=True), "disabled")
            self.assertEqual(reg.values[autostart.RUN_VALUE], stale)
            reg.approved = {autostart.RUN_VALUE: b"\x02\x00\x00\x00" + b"\x00" * 8}
            self.assertEqual(autostart.refresh("win32", {}, reg=reg, frozen=True), "updated")
            self.assertEqual(reg.values[autostart.RUN_VALUE], '"C:\\New\\SLAI Panel.exe" --background')
        self.assertEqual(reg.open_keys, 0)

    def test_cli_command(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(core.main(shell_args(autostart="on", demo=True)), 1)
            with mock.patch.object(autostart, "supported", return_value=True), \
                    mock.patch.object(autostart, "set_enabled") as set_enabled:
                self.assertEqual(core.main(shell_args(autostart="off")), 0)
            set_enabled.assert_called_once()
            self.assertFalse(set_enabled.call_args[0][0])
            with mock.patch.object(autostart, "supported", return_value=True), \
                    mock.patch.object(autostart, "set_enabled", side_effect=autostart.AutostartError("坏了")):
                self.assertEqual(core.main(shell_args(autostart="on")), 1)
        self.assertIn("已关闭开机自动启动", out.getvalue())
        self.assertIn("坏了", err.getvalue())

    def test_cli_refresh(self):
        for result, text in core.REFRESH_MESSAGES.items():
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.object(autostart, "supported", return_value=True), \
                    mock.patch.object(autostart, "refresh", return_value=result) as refresh, \
                    mock.patch.object(autostart, "set_enabled") as set_enabled:
                # Exit status 0 whether or not anything had to change (install.sh relies on it).
                self.assertEqual(core.main(shell_args(autostart="refresh", data_dir="/ignored")), 0)
            refresh.assert_called_once_with()
            set_enabled.assert_not_called()
            self.assertIn(text, out.getvalue())
        err = io.StringIO()
        with redirect_stderr(err), mock.patch.object(autostart, "supported", return_value=True), \
                mock.patch.object(autostart, "refresh", side_effect=autostart.AutostartError("写不了")):
            self.assertEqual(core.main(shell_args(autostart="refresh")), 1)
        self.assertIn("写不了", err.getvalue())

    def test_data_dir_for_the_login_item(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SCPANEL_HOME", None)
            self.assertIsNone(core.autostart_data_dir(shell_args()))
            self.assertEqual(core.autostart_data_dir(shell_args(data_dir="rel")), os.path.abspath("rel"))
            os.environ["SCPANEL_HOME"] = "/srv/scpanel"
            self.assertEqual(core.autostart_data_dir(shell_args()), os.path.abspath("/srv/scpanel"))


# ------------------------------------------------------------------- instance

class InstanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.join(self.tmp.name, "data")
        self.held = []

    def tearDown(self):
        for inst in self.held:
            inst.release()
        self.tmp.cleanup()

    def acquire(self, on_command=None):
        inst = instance.acquire(self.base, on_command)
        if inst is not None:
            self.held.append(inst)
        return inst

    def test_lock_and_state_file(self):
        first = self.acquire()
        self.assertIsNotNone(first)
        self.assertTrue(instance.is_running(self.base))
        self.assertIsNone(self.acquire())
        state = instance.read_state(self.base)
        self.assertEqual(state, {"pid": os.getpid(), "port": first.port, "secret": first.secret})
        if os.name == "posix":
            mode = stat.S_IMODE(os.stat(paths.desktop_state_path(self.base)).st_mode)
            self.assertEqual(mode, 0o600)
        first.release()
        first.release()  # twice is fine
        self.assertFalse(os.path.exists(paths.desktop_state_path(self.base)))
        self.assertFalse(instance.is_running(self.base))
        self.assertTrue(instance.wait_released(self.base, timeout=1))
        self.assertIsNotNone(self.acquire())

    def test_commands(self):
        got = []
        done = threading.Event()

        def on_command(cmd):
            got.append((cmd, threading.current_thread().name))
            done.set()

        self.acquire(on_command)
        self.assertEqual(instance.send_command(self.base, "show"), (True, ""))
        self.assertTrue(done.wait(5))
        done.clear()
        self.assertTrue(instance.contact(self.base, "quit"))
        self.assertTrue(done.wait(5))
        self.assertEqual([c for c, _ in got], ["show", "quit"])
        self.assertTrue(all(name != "MainThread" for _, name in got))
        ok, reason = instance.send_command(self.base, "reboot")
        self.assertFalse(ok)
        self.assertIn("拒绝", reason)

    def raw(self, port, payload):
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(payload)
            data = b""
            while True:
                chunk = s.recv(1024)
                if not chunk:
                    break
                data += chunk
        return json.loads(data.decode("utf-8")) if data.strip() else None

    def test_rejects_bad_requests(self):
        got = []
        inst = self.acquire(got.append)
        self.assertEqual(self.raw(inst.port, b'{"secret": "nope", "cmd": "quit"}\n'), {"ok": False})
        self.assertEqual(self.raw(inst.port, b'{"cmd": "quit"}\n'), {"ok": False})
        self.assertEqual(self.raw(inst.port, b'not json\n'), {"ok": False})
        self.assertEqual(self.raw(inst.port, b'["show"]\n'), {"ok": False})
        line = json.dumps({"secret": inst.secret, "cmd": "show"}).encode("utf-8") + b"\n"
        self.assertEqual(self.raw(inst.port, line), {"ok": True})
        deadline = time.time() + 5
        while not got and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(got, ["show"])

    def test_silent_client_times_out(self):
        inst = self.acquire()
        with mock.patch.object(instance, "CONN_TIMEOUT", 0.2):
            with socket.create_connection(("127.0.0.1", inst.port), timeout=5) as s:
                s.settimeout(5)
                t0 = time.time()
                data = s.recv(1024)
        self.assertLess(time.time() - t0, 4)
        self.assertIn(data, (b"", b'{"ok": false}\n'))

    def test_contact_without_a_running_copy(self):
        self.assertFalse(instance.contact(self.base, "show", timeout=1))
        ok, reason = instance.send_command(self.base, "show", timeout=1)
        self.assertIn("找不到", reason)
        os.makedirs(self.base)
        with open(paths.desktop_state_path(self.base), "w", encoding="utf-8") as f:
            json.dump({"pid": 1, "port": self._free_port(), "secret": "s"}, f)
        ok, reason = instance.send_command(self.base, "show", timeout=1)
        self.assertFalse(ok)
        self.assertIn("无法连接", reason)
        self.assertFalse(instance.is_running(self.base))

    @staticmethod
    def _free_port():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port


# -------------------------------------------------------------------- backend

class BackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.notifier = RecordingNotifier()
        self.backend = Backend(data_dir=self.tmp.name, demo=True, notifier=self.notifier)

    def tearDown(self):
        self.backend.stop()
        reset_logging()
        self.tmp.cleanup()

    def wait_first_round(self):
        deadline = time.time() + 60
        while time.time() < deadline:
            s = self.backend.summary()
            if s and s["updated_at"]:
                return s
            time.sleep(0.1)
        self.fail("no collection round finished")

    def test_start_serve_restart_stop(self):
        b = self.backend
        self.assertEqual(b.state, "stopped")
        self.assertIsNone(b.summary())
        self.assertIsNone(b.panel_url())
        self.assertFalse(b.alive())
        self.assertTrue(b.start())
        self.assertTrue(b.start())  # already running
        self.assertEqual(b.state, "ready")
        self.assertTrue(b.alive())
        self.assertEqual(b.base, os.path.join(self.tmp.name, "demo"))
        self.assertIs(b.app.notifier, self.notifier)
        self.assertIs(b.collector.notifier, self.notifier)
        port, token = b.port, b.app.token
        self.assertEqual(b.app.port, port)
        s = self.wait_first_round()
        self.assertTrue(s["demo"])
        self.assertIn("▶", s["title"])
        b.refresh()

        status, body = get("http://127.0.0.1:%d/api/summary" % port, token)
        self.assertEqual(status, 200)
        self.assertIn("title", json.loads(body.decode("utf-8")))

        # One-time launch code: the first visit gets the token, a second one does not.
        url = b.panel_url()
        self.assertTrue(url.startswith("http://127.0.0.1:%d/?c=" % port))
        self.assertNotIn(token, url)
        self.assertNotEqual(url, b.browser_url())
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("GET", url[len("http://127.0.0.1:%d" % port):])
        resp = conn.getresponse()
        body, cookie = resp.read(), resp.getheader("Set-Cookie").split(";")[0]
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn(('content="%s"' % token).encode("utf-8"), body)
        status, body = get(url)
        self.assertNotIn(token.encode("utf-8"), body)

        # Restart keeps the port, the token and the cookie, so an open window keeps working.
        gen, secret = b.generation, b.app.cookie_secret
        self.assertTrue(b.restart())
        self.assertEqual(b.generation, gen + 1)
        self.assertEqual(b.state, "ready")
        if b.port == port:
            self.assertEqual(b.app.token, token)
            self.assertEqual(b.app.cookie_secret, secret)
        else:
            # Only Windows, where the old port can be refused (see below): both renewed.
            self.assertNotEqual(b.app.token, token)
            self.assertNotEqual(b.app.cookie_secret, secret)
        if os.name != "nt":
            # Windows may refuse the old port while its connections linger in TIME_WAIT;
            # the backend then takes another one.
            self.assertEqual(b.port, port)
            # Reloading the open window (used code, but the cookie) still shows the page.
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("GET", url[len("http://127.0.0.1:%d" % port):], headers={"Cookie": cookie})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 200)
        port = b.port
        status, _ = get("http://127.0.0.1:%d/api/health" % port)
        self.assertEqual(status, 200)

        b.stop()
        b.stop()
        self.assertEqual(b.state, "stopped")
        self.assertIsNone(b.port)
        self.assertFalse(b.alive())
        with self.assertRaises(OSError):
            get("http://127.0.0.1:%d/api/health" % port)

    def test_restart_moves_when_the_port_is_taken(self):
        b = self.backend
        b.start()
        port, token, secret = b.port, b.app.token, b.app.cookie_secret
        b.stop()
        squatter = socket.socket()
        try:
            squatter.bind(("127.0.0.1", port))
            squatter.listen(1)
            self.assertTrue(b.start())
            self.assertNotEqual(b.port, port)
        finally:
            squatter.close()
        # The old window keeps sending the old token to the old port, where someone else may
        # now listen: neither it nor the old cookie secret opens the backend on its new port.
        self.assertNotEqual(b.app.token, token)
        self.assertNotEqual(b.app.cookie_secret, secret)
        self.assertEqual(b.token, b.app.token)
        root = "http://127.0.0.1:%d" % b.port
        self.assertEqual(get(root + "/api/summary", token)[0], 401)
        self.assertEqual(get(root + "/api/summary", b.app.token)[0], 200)
        conn = http.client.HTTPConnection("127.0.0.1", b.port, timeout=30)
        conn.request("GET", "/api/summary", headers={"Cookie": "scpanel_t_%d=%s" % (b.port, secret)})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 401)
        # Restarting again on the new port keeps the new secrets.
        port, token, secret = b.port, b.app.token, b.app.cookie_secret
        self.assertTrue(b.restart())
        if b.port == port:
            self.assertEqual((b.app.token, b.app.cookie_secret), (token, secret))

    def test_fail_if_dead(self):
        b = self.backend
        self.assertFalse(b.fail_if_dead("x"))  # stopped
        b.start()
        self.assertFalse(b.fail_if_dead("x"))  # running
        self.assertEqual(b.state, "ready")
        b.httpd.shutdown()  # the server loop ends on its own
        deadline = time.time() + 10
        while b.alive() and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(b.fail_if_dead("本地网页服务意外停止"))
        self.assertEqual((b.state, b.error), ("failed", "本地网页服务意外停止"))
        self.assertFalse(b.fail_if_dead("again"))
        self.assertEqual(b.error, "本地网页服务意外停止")

    def test_restart_is_not_mistaken_for_a_dead_server(self):
        # While "restart backend" stops the old backend, its server thread is gone but the
        # state still reads "ready". A status poll in that gap must neither report the
        # backend as dead nor tear down the one that start() brings up next.
        sh = Shell(shell_args(data_dir=self.tmp.name, demo=True), tray_factory=FakeTray,
                   open_window=lambda *a, **kw: "fake")
        sh.tray = FakeTray(sh)
        b = sh.backend
        # Stop inline, not with addCleanup: cleanups run after tearDown has removed the
        # temporary folder, and Windows cannot delete a database that is still open.
        try:
            self._restart_while_polling(sh, b)
        finally:
            b.stop()

    def _restart_while_polling(self, sh, b):
        self.assertTrue(b.start())
        polls = []
        release = b._release

        def slow_release():
            release()
            if not polls:
                t = threading.Thread(target=sh.poll, name="poll-during-stop")
                t.start()
                polls.append(t)
                time.sleep(0.5)  # the poll runs while the state still reads "ready"

        b._release = slow_release
        with mock.patch.object(b, "fail_if_dead", wraps=b.fail_if_dead) as checked:
            sh._restart_backend()
            polls[0].join(20)
        self.assertFalse(polls[0].is_alive())
        checked.assert_called_once()  # the poll did see a "ready" backend without a thread
        self.assertEqual(b.state, "ready")
        self.assertTrue(b.alive())
        self.assertEqual(sh.notifier.pending(), 0)
        self.assertEqual(sh.title(), "…")  # not "后端出错"

    def test_fail(self):
        b = self.backend
        b.start()
        b.fail("本地网页服务意外停止")
        self.assertEqual((b.state, b.error), ("failed", "本地网页服务意外停止"))
        self.assertFalse(b.alive())
        self.assertIsNone(b.summary())
        self.assertTrue(b.restart())
        self.assertEqual(b.state, "ready")
        self.assertIsNone(b.error)

    def test_setup_failure(self):
        blocker = os.path.join(self.tmp.name, "file")
        with open(blocker, "w", encoding="utf-8") as f:
            f.write("x")
        b = Backend(data_dir=os.path.join(blocker, "sub"), demo=True, notifier=self.notifier)
        self.assertFalse(b.start())
        self.assertEqual(b.state, "failed")
        self.assertTrue(b.error.startswith("无法打开数据目录或数据库"))
        b.stop()
        self.assertEqual(b.state, "stopped")

    def test_bind_failure(self):
        with mock.patch("scpanel.server.make_server", side_effect=OSError(98, "Address in use")):
            self.assertFalse(self.backend.start())
        self.assertEqual(self.backend.state, "failed")
        self.assertIn("Address in use", self.backend.error)
        self.assertIsNone(self.backend.store)


# --------------------------------------------------------------- shell runs

class ShellRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {core.NO_NOTIFICATIONS_ENV: ""})
        env.start()
        self.addCleanup(env.stop)
        self.trays = []
        self.opened = []

    def tearDown(self):
        reset_logging()
        self.tmp.cleanup()

    def tray(self, shell):
        t = FakeTray(shell)
        self.trays.append(t)
        return t

    def shell(self, **kw):
        kw.setdefault("data_dir", self.tmp.name)
        kw.setdefault("demo", True)
        return Shell(shell_args(**kw), tray_factory=self.tray, find_browser=lambda: None,
                     open_window=lambda url, profile, focus_existing=True, **kw: self.opened.append(url) or "fake")

    def test_self_test(self):
        out_path = os.path.join(self.tmp.name, "out", "selftest.json")
        sh = self.shell(self_test=out_path)
        out = io.StringIO()
        with redirect_stdout(out):
            code = sh.run()
        with open(out_path, "r", encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["ok"])
        self.assertEqual(result["tray"], "fake")
        self.assertIsNone(result["browser"])
        names = [c["name"] for c in result["checks"]]
        for name in ("backend", "health", "summary", "first_round", "tray_refresh", "notify", "launch_code",
                     "browser", "shutdown"):
            self.assertIn(name, names)
        for c in result["checks"]:
            self.assertEqual(set(c), {"name", "ok", "required", "detail"})
            if c["required"]:
                self.assertTrue(c["ok"], c)
        tray = self.trays[0]
        self.assertIn(("自检", "SLAI 算力面板自检通知"), tray.notes)
        self.assertGreater(tray.refreshes, 0)
        self.assertEqual(self.opened, [])  # a self-test opens no window
        self.assertEqual(sh.backend.state, "stopped")
        self.assertFalse(instance.is_running(sh.base))
        self.assertFalse(os.path.exists(paths.desktop_state_path(sh.base)))
        self.assertIn("自检通过", out.getvalue())

    def test_self_test_reports_a_failed_backend(self):
        out_path = os.path.join(self.tmp.name, "st.json")
        sh = self.shell(self_test=out_path)
        sh.backend = FakeBackend("failed", error="数据库损坏")
        sh.backend.start = lambda: False
        with redirect_stdout(io.StringIO()):
            code = sh.run()
        with open(out_path, "r", encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        backend = next(c for c in result["checks"] if c["name"] == "backend")
        self.assertEqual((backend["ok"], backend["detail"]), (False, "数据库损坏"))

    def test_second_launch_hands_over(self):
        first = self.shell(background=True)
        codes = []
        t = threading.Thread(target=lambda: codes.append(first.run()))
        t.start()
        try:
            deadline = time.time() + 30
            while first.backend.state != "ready" and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(first.backend.state, "ready")
            self.assertEqual(self.opened, [])  # --background: no window at start

            # A second launch asks the first one to show its window and exits.
            second = self.shell()
            self.assertEqual(second.run(), 0)
            deadline = time.time() + 10
            while not self.opened and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(self.opened), 1)
            self.assertIn("/?c=", self.opened[0])

            # A self-test does not take over a running copy.
            st = os.path.join(self.tmp.name, "st.json")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(self.shell(self_test=st).run(), 1)
            with open(st, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["checks"][0]["name"], "instance")

            # --quit stops the running copy and returns once it has exited.
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(self.shell(quit=True).run(), 0)
            self.assertIn("已退出", out.getvalue())
            t.join(20)
            self.assertFalse(t.is_alive())
            self.assertEqual(codes, [0])
            self.assertEqual(first.backend.state, "stopped")
        finally:
            first.quit()
            t.join(20)

    def test_quit_without_a_running_copy(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(self.shell(quit=True).run(), 0)
        self.assertIn("没有在运行", out.getvalue())
        self.assertEqual(self.trays, [])

    def test_opens_the_window_once_ready_and_quits_on_request(self):
        sh = self.shell()
        codes = []
        t = threading.Thread(target=lambda: codes.append(sh.run()))
        t.start()
        try:
            deadline = time.time() + 30
            while not self.opened and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(self.opened), 1)
            self.assertEqual(sh.backend.state, "ready")
            sh.invoke("quit")
            t.join(20)
            self.assertEqual(codes, [0])
        finally:
            sh.quit()
            t.join(20)

    def test_tray_failure_falls_back_to_headless(self):
        class BrokenTray(FakeTray):
            def run(self):
                raise OSError("Shell_NotifyIcon failed")

        sh = Shell(shell_args(data_dir=self.tmp.name, demo=True, background=True),
                   tray_factory=BrokenTray, find_browser=lambda: None)
        codes = []
        t = threading.Thread(target=lambda: codes.append(sh.run()))
        t.start()
        try:
            deadline = time.time() + 10
            while not isinstance(sh.tray, core.HeadlessTray) and time.time() < deadline:
                time.sleep(0.05)
            self.assertIsInstance(sh.tray, core.HeadlessTray)
        finally:
            sh.quit()
            t.join(20)
        self.assertEqual(codes, [0])


# --------------------------------------------------------------- entry points

class EntryPointTests(unittest.TestCase):
    def load(self, name):
        import importlib.util
        spec = importlib.util.spec_from_file_location("entry_" + name, os.path.join(ENTRY_DIR, name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_app_argv(self):
        mod = self.load("entry_app")
        commands = ("serve", "app", "doctor", "top", "snapshot", "version")
        self.assertEqual(mod.app_argv([], commands), ["app"])
        self.assertEqual(mod.app_argv(["--background"], commands), ["app", "--background"])
        self.assertEqual(mod.app_argv(["--demo", "--self-test", "x.json"], commands),
                         ["app", "--demo", "--self-test", "x.json"])
        self.assertEqual(mod.app_argv(["version"], commands), ["version"])
        self.assertEqual(mod.app_argv(["--demo", "snapshot"], commands), ["--demo", "snapshot"])

    def test_library_path_is_restored_for_child_programs(self):
        for name in ("entry_app", "entry_cli"):
            mod = self.load(name)
            env = {"LD_LIBRARY_PATH": "/bundle/_internal", "LD_LIBRARY_PATH_ORIG": "/opt/lib"}
            mod._restore_library_path(env, frozen=True, platform="linux")
            self.assertEqual(env["LD_LIBRARY_PATH"], "/opt/lib")
            env = {"LD_LIBRARY_PATH": "/bundle/_internal"}
            mod._restore_library_path(env, frozen=True, platform="linux")
            self.assertNotIn("LD_LIBRARY_PATH", env)
            env = {"LD_LIBRARY_PATH": "/x"}
            mod._restore_library_path(env, frozen=False, platform="linux")
            mod._restore_library_path(env, frozen=True, platform="win32")
            self.assertEqual(env, {"LD_LIBRARY_PATH": "/x"})

    def run_entry(self, name, *args):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["PYTHONIOENCODING"] = "utf-8"
        script = os.path.join(ENTRY_DIR, name + ".py")
        return subprocess.run([sys.executable, script] + list(args), capture_output=True, timeout=60,
                              env=env, cwd=tempfile.gettempdir())

    def test_entry_scripts_run_from_a_checkout(self):
        for name in ("entry_app", "entry_cli"):
            out = self.run_entry(name, "version")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertTrue(out.stdout.decode("utf-8", "replace").startswith("scpanel "), name)
        out = self.run_entry("entry_app", "--help")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("--self-test", out.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
