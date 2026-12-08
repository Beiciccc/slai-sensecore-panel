"""Windows tray (scpanel.desktop.win32) without real Win32 calls: structure layouts, the
prototype table, and the tray logic driven by a fake API. Runs on every platform."""

import collections
import ctypes
import os
import queue
import sys
import threading
import time
import unittest

from _util import ROOT
from scpanel.desktop import win32 as w

ICONS = os.path.join(ROOT, "scpanel", "desktop", "icons")
MenuItem = collections.namedtuple("MenuItem", "kind label action enabled checked default")
PTR64 = ctypes.sizeof(ctypes.c_void_p) == 8


# ------------------------------------------------------------------ layouts

class LayoutTest(unittest.TestCase):
    def off(self, struct, name):
        return getattr(struct, name).offset

    @unittest.skipUnless(PTR64, "64-bit layout")
    def test_notifyicondata_64(self):
        S = w.NOTIFYICONDATAW
        self.assertEqual(ctypes.sizeof(S), 976)
        expect = {"cbSize": 0, "hWnd": 8, "uID": 16, "uFlags": 20, "uCallbackMessage": 24,
                  "hIcon": 32, "szTip": 40, "dwState": 296, "dwStateMask": 300, "szInfo": 304,
                  "u": 816, "szInfoTitle": 820, "dwInfoFlags": 948, "guidItem": 952,
                  "hBalloonIcon": 968}
        for name, off in expect.items():
            self.assertEqual(self.off(S, name), off, name)
        self.assertEqual(S.szTip.size, 256)
        self.assertEqual(S.szInfo.size, 512)
        self.assertEqual(S.szInfoTitle.size, 128)
        # the anonymous union: uTimeout and uVersion share offset 816
        nid = S()
        nid.uVersion = 4
        self.assertEqual(nid.uTimeout, 4)
        self.assertEqual(ctypes.sizeof(w.GUID), 16)
        self.assertEqual(ctypes.alignment(w.GUID), 4)

    @unittest.skipUnless(PTR64, "64-bit layout")
    def test_other_structs_64(self):
        self.assertEqual(ctypes.sizeof(w.WNDCLASSEXW), 80)
        expect = {"cbSize": 0, "style": 4, "lpfnWndProc": 8, "cbClsExtra": 16, "cbWndExtra": 20,
                  "hInstance": 24, "hIcon": 32, "hCursor": 40, "hbrBackground": 48,
                  "lpszMenuName": 56, "lpszClassName": 64, "hIconSm": 72}
        for name, off in expect.items():
            self.assertEqual(self.off(w.WNDCLASSEXW, name), off, name)
        self.assertEqual(ctypes.sizeof(w.MSG), 48)
        for name, off in {"hwnd": 0, "message": 8, "wParam": 16, "lParam": 24, "time": 32,
                          "pt": 36}.items():
            self.assertEqual(self.off(w.MSG, name), off, name)
        self.assertEqual(ctypes.sizeof(w.POINT), 8)
        self.assertEqual(ctypes.sizeof(w.WPARAM), 8)
        self.assertEqual(ctypes.sizeof(w.LPARAM), 8)
        self.assertEqual(ctypes.sizeof(w.LRESULT), 8)

    def test_fixed_widths(self):
        for t, n in ((w.DWORD, 4), (w.UINT, 4), (w.LONG, 4), (w.BOOL, 4), (w.WORD, 2),
                     (w.WCHAR, 2), (w.ATOM, 2), (w.INT, 4)):
            self.assertEqual(ctypes.sizeof(t), n)
        self.assertEqual(ctypes.sizeof(w.WPARAM), ctypes.sizeof(ctypes.c_void_p))
        # LPARAM is signed (LONG_PTR), WPARAM unsigned (UINT_PTR)
        self.assertEqual(w.LPARAM(-1).value, -1)
        self.assertGreater(w.WPARAM(-1).value, 0)

    def test_dpi_context_constant(self):
        v = ctypes.c_void_p(w.DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2).value
        self.assertEqual(v, (1 << (8 * ctypes.sizeof(ctypes.c_void_p))) - 4)

    def test_message_constants(self):
        self.assertEqual((w.WM_CONTEXTMENU, w.WM_LBUTTONUP, w.WM_RBUTTONUP), (0x7B, 0x202, 0x205))
        self.assertEqual((w.NIN_SELECT, w.NIN_KEYSELECT, w.NIN_BALLOONUSERCLICK),
                         (0x400, 0x401, 0x405))
        self.assertEqual(w.BASE_FLAGS, 0x01 | 0x02 | 0x04 | 0x80)
        self.assertEqual((w.WM_TRAY, w.WM_WAKE), (0x8001, 0x8002))
        self.assertEqual((w.NIM_ADD, w.NIM_MODIFY, w.NIM_DELETE, w.NIM_SETVERSION), (0, 1, 2, 4))
        self.assertEqual((w.TPM_RETURNCMD, w.TPM_RIGHTBUTTON, w.TPM_NONOTIFY), (0x100, 0x2, 0x80))
        self.assertEqual((w.MF_GRAYED, w.MF_CHECKED, w.MF_SEPARATOR), (0x1, 0x8, 0x800))


# ------------------------------------------------------------------ prototypes

EXPECTED = {
    # name: (dll, restype, argtypes) as documented on learn.microsoft.com
    "GetModuleHandleW": ("kernel32", w.HMODULE, (w.LPCWSTR,)),
    "CreateMutexW": ("kernel32", w.HANDLE, (w.LPVOID, w.BOOL, w.LPCWSTR)),
    "GetConsoleWindow": ("kernel32", w.HWND, ()),
    "SetConsoleCtrlHandler": ("kernel32", w.BOOL, (w.HANDLER_ROUTINE, w.BOOL)),
    "GetCurrentProcessId": ("kernel32", w.DWORD, ()),
    "RegisterClassExW": ("user32", w.ATOM, (ctypes.POINTER(w.WNDCLASSEXW),)),
    "CreateWindowExW": ("user32", w.HWND, (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, w.INT, w.INT,
                                           w.INT, w.INT, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)),
    "DefWindowProcW": ("user32", w.LRESULT, (w.HWND, w.UINT, w.WPARAM, w.LPARAM)),
    "DestroyWindow": ("user32", w.BOOL, (w.HWND,)),
    "GetMessageW": ("user32", w.BOOL, (ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)),
    "TranslateMessage": ("user32", w.BOOL, (ctypes.POINTER(w.MSG),)),
    "DispatchMessageW": ("user32", w.LRESULT, (ctypes.POINTER(w.MSG),)),
    "PostMessageW": ("user32", w.BOOL, (w.HWND, w.UINT, w.WPARAM, w.LPARAM)),
    "PostQuitMessage": ("user32", None, (w.INT,)),
    "RegisterWindowMessageW": ("user32", w.UINT, (w.LPCWSTR,)),
    "ChangeWindowMessageFilterEx": ("user32", w.BOOL, (w.HWND, w.UINT, w.DWORD, w.LPVOID)),
    "SetTimer": ("user32", w.WPARAM, (w.HWND, w.WPARAM, w.UINT, w.LPVOID)),
    "KillTimer": ("user32", w.BOOL, (w.HWND, w.WPARAM)),
    "CreatePopupMenu": ("user32", w.HMENU, ()),
    "AppendMenuW": ("user32", w.BOOL, (w.HMENU, w.UINT, w.WPARAM, w.LPCWSTR)),
    "SetMenuDefaultItem": ("user32", w.BOOL, (w.HMENU, w.UINT, w.UINT)),
    "TrackPopupMenuEx": ("user32", w.BOOL, (w.HMENU, w.UINT, w.INT, w.INT, w.HWND, w.LPVOID)),
    "DestroyMenu": ("user32", w.BOOL, (w.HMENU,)),
    "GetCursorPos": ("user32", w.BOOL, (ctypes.POINTER(w.POINT),)),
    "LoadImageW": ("user32", w.HANDLE, (w.HINSTANCE, w.LPCWSTR, w.UINT, w.INT, w.INT, w.UINT)),
    "LoadIconW": ("user32", w.HICON, (w.HINSTANCE, w.LPVOID)),
    "DestroyIcon": ("user32", w.BOOL, (w.HICON,)),
    "GetSystemMetrics": ("user32", w.INT, (w.INT,)),
    "GetSystemMetricsForDpi": ("user32", w.INT, (w.INT, w.UINT)),
    "GetDpiForSystem": ("user32", w.UINT, ()),
    "SetProcessDpiAwarenessContext": ("user32", w.BOOL, (w.HANDLE,)),
    "SetProcessDpiAwareness": ("shcore", w.LONG, (w.INT,)),
    "SetProcessDPIAware": ("user32", w.BOOL, ()),
    "EnumWindows": ("user32", w.BOOL, (w.WNDENUMPROC, w.LPARAM)),
    "IsWindowVisible": ("user32", w.BOOL, (w.HWND,)),
    "IsIconic": ("user32", w.BOOL, (w.HWND,)),
    "GetWindowTextLengthW": ("user32", w.INT, (w.HWND,)),
    "GetWindowTextW": ("user32", w.INT, (w.HWND, ctypes.c_wchar_p, w.INT)),
    "GetClassNameW": ("user32", w.INT, (w.HWND, ctypes.c_wchar_p, w.INT)),
    "GetWindowThreadProcessId": ("user32", w.DWORD, (w.HWND, ctypes.POINTER(w.DWORD))),
    "ShowWindow": ("user32", w.BOOL, (w.HWND, w.INT)),
    "SetForegroundWindow": ("user32", w.BOOL, (w.HWND,)),
    "AllowSetForegroundWindow": ("user32", w.BOOL, (w.DWORD,)),
    "Shell_NotifyIconW": ("shell32", w.BOOL, (w.DWORD, ctypes.POINTER(w.NOTIFYICONDATAW))),
}


class FakeWinDLL:
    """Hands out real ctypes function pointers, so bad argtypes/restype raise as on Windows."""

    # Any C library with an "abs" export will do: msvcrt on Windows, the process itself elsewhere.
    libc = ctypes.CDLL("msvcrt") if os.name == "nt" else ctypes.CDLL(None)
    bound = {}

    def __init__(self, name, use_last_error=False):
        self.name = name
        self.use_last_error = use_last_error

    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        fn = self.libc._FuncPtr(("abs", self.libc))
        FakeWinDLL.bound[attr] = (self.name, fn)
        return fn


class PrototypeTest(unittest.TestCase):
    def test_bindings(self):
        had = hasattr(ctypes, "WinDLL")
        old = getattr(ctypes, "WinDLL", None)
        ctypes.WinDLL = FakeWinDLL
        FakeWinDLL.bound = {}
        try:
            api = w._Api()
        finally:
            if had:
                ctypes.WinDLL = old
            else:
                del ctypes.WinDLL
        self.assertEqual(set(FakeWinDLL.bound), set(EXPECTED))
        for name, (dll, restype, argtypes) in EXPECTED.items():
            got_dll, fn = FakeWinDLL.bound[name]
            self.assertEqual(got_dll, dll, name)
            self.assertIs(getattr(api, name), fn)
            self.assertEqual(fn.restype, restype, name)
            self.assertEqual(tuple(fn.argtypes), argtypes, name)
            for t in fn.argtypes:  # handles and pointers must be pointer-sized
                if t in (w.HANDLE, w.WPARAM, w.LPARAM) or t.__name__.startswith("LP_"):
                    self.assertEqual(ctypes.sizeof(t), ctypes.sizeof(ctypes.c_void_p), name)
        self.assertTrue(all(FakeWinDLL("x", True).use_last_error for _ in [0]))


# ------------------------------------------------------------------ text

class TextTest(unittest.TestCase):
    def test_fit(self):
        self.assertEqual(w.utf16_fit("abc", 5), "abc".encode("utf-16-le"))
        out = w.utf16_fit("x" * 300, 127).decode("utf-16-le")
        self.assertEqual(len(out), 127)
        self.assertTrue(out.endswith("…"))
        # an emoji is two units; a cut must not split it
        s = "a" * 125 + "\U0001F600" + "b"
        out = w.utf16_fit(s, 127).decode("utf-16-le")
        self.assertEqual(out, "a" * 125 + "…")
        s = "a" * 124 + "\U0001F600" + "bb"
        out = w.utf16_fit(s, 127).decode("utf-16-le")
        self.assertEqual(out, "a" * 124 + "\U0001F600" + "…")

    def test_set_text(self):
        nid = w.NOTIFYICONDATAW()
        w._set_text(nid, "szTip", "SLAI 算力面板\n▶3 ⏳1")
        self.assertEqual(w._get_text(nid, "szTip"), "SLAI 算力面板\n▶3 ⏳1")
        w._set_text(nid, "szInfoTitle", "标" * 100)
        t = w._get_text(nid, "szInfoTitle")
        self.assertEqual(len(t), 63)
        w._set_text(nid, "szInfo", "x" * 1000)
        self.assertEqual(len(w._get_text(nid, "szInfo")), 255)
        # neighbours untouched
        self.assertEqual(nid.uTimeout, 0)
        self.assertEqual(nid.dwInfoFlags, 0)

    def test_clean_and_label(self):
        self.assertEqual(w.clean_text("a\tb\r\nc"), "a b c")
        self.assertEqual(w.clean_text("a\n\n b ", multiline=True), "a\nb")
        self.assertEqual(w.menu_label("R&D\t1"), "R&&D 1")
        self.assertEqual(w._signed16(0xFFFB), -5)
        self.assertEqual(w._signed16(1000), 1000)


# ------------------------------------------------------------------ fake API and shell

class FakeShell:
    def __init__(self):
        self.icons_dir = ICONS
        self.state = "normal"
        self.tip = "SLAI 算力面板\n▶3 ⏳1"
        self.calls = []
        self.called = threading.Event()

    def icon_state(self):
        return self.state

    def tooltip(self):
        return self.tip

    def icon_path(self, state=None, kind="ico"):
        return os.path.join(ICONS, {"normal": "tray", "alert": "tray-alert",
                                    "error": "tray-error"}[state or self.state] + "." + kind)

    def menu(self):
        return [MenuItem("info", "▶3 ⏳1", None, False, False, False),
                MenuItem("separator", "", None, True, False, False),
                MenuItem("action", "打开面板", "open_panel", True, False, True),
                MenuItem("action", "开机自动启动", "toggle_autostart", False, True, False),
                MenuItem("separator", "", None, True, False, False),
                MenuItem("action", "退出 SLAI 算力面板", "quit", True, False, False)]

    def _record(self, *call):
        self.calls.append(call)
        self.called.set()

    def invoke(self, name):
        self._record("invoke", name)

    def notification_clicked(self):
        self._record("notification_clicked")

    def quit(self):
        self._record("quit")


class FakeApi:
    def __init__(self, add_ok=True, version_ok=True, balloon_user_ok=True, console=False):
        self.add_ok, self.version_ok, self.balloon_user_ok = add_ok, version_ok, balloon_user_ok
        self.console = console
        self.q = queue.Queue()
        self.handles = 0x1000
        self.live_icons = set()
        self.nid_log = []
        self.menu_items = []
        self.default_item = None
        self.track = None
        self.menu_choice = 0
        self.timers = set()
        self.windows = []
        self.destroyed = []
        self.ctrl = []
        self.lock = threading.Lock()
        self.GetSystemMetricsForDpi = lambda m, dpi: {w.SM_CXSMICON: 20, w.SM_CYSMICON: 20,
                                                      w.SM_CXICON: 40, w.SM_CYICON: 40}[m]
        self.GetDpiForSystem = lambda: 120
        self.ChangeWindowMessageFilterEx = lambda *a: 1
        self.load_sizes = []

    def _h(self):
        with self.lock:
            self.handles += 0x10
            return self.handles

    def last_error(self):
        return 0

    def GetModuleHandleW(self, name):
        return 0x400000

    def RegisterClassExW(self, pwc):
        wc = pwc._obj
        assert wc.cbSize == ctypes.sizeof(w.WNDCLASSEXW)
        assert wc.lpszClassName == w.CLASS_NAME
        return 0xC0DE

    def CreateWindowExW(self, ex, cls, title, style, x, y, cx, cy, parent, menu, inst, param):
        assert parent is None  # not HWND_MESSAGE: TaskbarCreated must arrive
        hwnd = self._h()
        self.windows.append((hwnd, threading.get_ident()))
        return hwnd

    def RegisterWindowMessageW(self, name):
        assert name == "TaskbarCreated"
        return 0xC123

    def DefWindowProcW(self, hwnd, msg, wp, lp):
        return 0

    def _send(self, hwnd, msg, wp=0, lp=0):
        return w._wndproc(hwnd, msg, wp, lp)  # through the real ctypes callback thunk

    def DestroyWindow(self, hwnd):
        self.destroyed.append(hwnd)
        self._send(hwnd, w.WM_DESTROY)
        self._send(hwnd, w.WM_NCDESTROY)
        return 1

    def PostMessageW(self, hwnd, msg, wp, lp):
        self.q.put((hwnd, msg, wp, lp))
        return 1

    def PostQuitMessage(self, code):
        self.q.put((None, w.WM_QUIT, code, 0))

    def GetMessageW(self, pmsg, hwnd, lo, hi):
        h, msg, wp, lp = self.q.get()
        m = pmsg._obj
        m.hwnd, m.message, m.wParam, m.lParam = h, msg, wp, lp
        return 0 if msg == w.WM_QUIT else 1

    def TranslateMessage(self, pmsg):
        return 0

    def DispatchMessageW(self, pmsg):
        m = pmsg._obj
        return self._send(m.hwnd, m.message, m.wParam, m.lParam) if m.hwnd else 0

    def SetTimer(self, hwnd, tid, ms, proc):
        self.timers.add((hwnd, tid))
        return tid

    def KillTimer(self, hwnd, tid):
        had = (hwnd, tid) in self.timers
        self.timers.discard((hwnd, tid))
        return int(had)

    def GetSystemMetrics(self, m):
        return {w.SM_MENUDROPALIGNMENT: 0}.get(m, 16)

    def LoadImageW(self, inst, path, kind, cx, cy, flags):
        assert kind == w.IMAGE_ICON and flags == w.LR_LOADFROMFILE and os.path.isfile(path)
        self.load_sizes.append((os.path.basename(path), cx, cy))
        h = self._h()
        self.live_icons.add(h)
        return h

    def LoadIconW(self, inst, ident):
        return 0x7F00

    def DestroyIcon(self, h):
        assert h in self.live_icons, "destroying an icon twice or a shared one"
        self.live_icons.discard(h)
        return 1

    def Shell_NotifyIconW(self, op, pnid):
        nid = pnid._obj
        assert nid.cbSize == ctypes.sizeof(w.NOTIFYICONDATAW)
        rec = {"op": op, "flags": nid.uFlags, "hwnd": nid.hWnd, "id": nid.uID,
               "cb": nid.uCallbackMessage, "icon": nid.hIcon, "tip": w._get_text(nid, "szTip"),
               "title": w._get_text(nid, "szInfoTitle"), "info": w._get_text(nid, "szInfo"),
               "infoflags": nid.dwInfoFlags, "balloon": nid.hBalloonIcon,
               "version": nid.uVersion}
        self.nid_log.append(rec)
        if op == w.NIM_ADD:
            return int(self.add_ok)
        if op == w.NIM_SETVERSION:
            return int(self.version_ok)
        if op == w.NIM_MODIFY:
            if not self.add_ok:
                return 0
            if rec["infoflags"] & w.NIIF_USER and not self.balloon_user_ok:
                return 0
            if rec["icon"] and rec["icon"] != 0x7F00:
                assert rec["icon"] in self.live_icons, "icon handle used after DestroyIcon"
            return 1
        return 1

    def CreatePopupMenu(self):
        self.menu_items = []
        return self._h()

    def AppendMenuW(self, hmenu, flags, ident, label):
        self.menu_items.append((flags, ident, label))
        return 1

    def SetMenuDefaultItem(self, hmenu, ident, by_pos):
        self.default_item = (ident, by_pos)
        return 1

    def SetForegroundWindow(self, hwnd):
        return 1

    def TrackPopupMenuEx(self, hmenu, flags, x, y, hwnd, params):
        self.track = (flags, x, y, hwnd)
        return self.menu_choice

    def DestroyMenu(self, hmenu):
        return 1

    def GetCursorPos(self, ppt):
        ppt._obj.x, ppt._obj.y = 10, 20
        return 1

    def GetConsoleWindow(self):
        return 0x99 if self.console else None

    def SetConsoleCtrlHandler(self, handler, add):
        self.ctrl.append((handler, add))
        return 1


def run_tray(api, shell):
    """Create the tray on a worker thread and run its loop there (as the main thread would)."""
    w._class_atom = None
    holder = {}
    ready = threading.Event()

    def main():
        tray = w.WinTray(shell, api)
        tray._create()
        holder["tray"] = tray
        ready.set()
        tray.run()

    t = threading.Thread(target=main, daemon=True)
    t.start()
    assert ready.wait(5)
    tray = holder["tray"]
    deadline = time.time() + 5
    while not tray._running and time.time() < deadline:
        time.sleep(0.01)
    return tray, t


def wait_for(cond, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return False


class TrayTest(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.shell = FakeShell()
        self.tray, self.thread = run_tray(self.api, self.shell)

    def tearDown(self):
        self.tray.stop()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    def ops(self, op):
        return [r for r in self.api.nid_log if r["op"] == op]

    def post(self, msg, wp=0, lp=0):
        self.api.PostMessageW(self.tray._hwnd, msg, wp, lp)

    def test_add_and_version(self):
        add = self.ops(w.NIM_ADD)[0]
        self.assertEqual(add["flags"], w.NIF_MESSAGE | w.NIF_ICON | w.NIF_TIP | w.NIF_SHOWTIP)
        self.assertEqual(add["cb"], w.WM_TRAY)
        self.assertEqual(add["id"], w.ICON_ID)
        self.assertEqual(add["tip"], self.shell.tip)
        self.assertIn(add["icon"], self.api.live_icons)
        self.assertEqual(self.ops(w.NIM_SETVERSION)[0]["version"], w.NOTIFYICON_VERSION_4)
        self.assertTrue(self.tray._v4)
        self.assertIn(("tray.ico", 20, 20), self.api.load_sizes)
        self.assertIn(("app.ico", 40, 40), self.api.load_sizes)
        d = self.tray.diagnostics()
        self.assertTrue(d["icon_visible"] and d["icon_from_file"] and d["balloon_icon"])

    def test_refresh_switches_icon(self):
        first = self.ops(w.NIM_ADD)[0]["icon"]
        self.shell.state = "alert"
        self.shell.tip = "x" * 300
        self.tray.refresh()
        self.assertTrue(wait_for(lambda: self.ops(w.NIM_MODIFY)))
        mod = self.ops(w.NIM_MODIFY)[-1]
        self.assertNotEqual(mod["icon"], first)
        self.assertNotIn(first, self.api.live_icons)  # old handle released after the switch
        self.assertEqual(len(mod["tip"]), 127)
        self.assertIn(("tray-alert.ico", 20, 20), self.api.load_sizes)
        # same state again: no reload
        n = len(self.api.load_sizes)
        self.tray.refresh()
        self.assertTrue(wait_for(lambda: len(self.ops(w.NIM_MODIFY)) >= 2))
        self.assertEqual(len(self.api.load_sizes), n)

    def test_notify_from_other_thread(self):
        self.assertTrue(self.tray.notify("SLAI 算力面板：任务完成", "第一行\n第二行\t尾"))
        rec = self.ops(w.NIM_MODIFY)[-1]
        self.assertTrue(rec["flags"] & w.NIF_INFO)
        self.assertTrue(rec["flags"] & w.NIF_SHOWTIP)
        self.assertEqual(rec["infoflags"], w.NIIF_USER | w.NIIF_LARGE_ICON)
        self.assertTrue(rec["balloon"])
        self.assertEqual(rec["title"], "SLAI 算力面板：任务完成")
        self.assertEqual(rec["info"], "第一行\n第二行 尾")

    def test_notify_falls_back_to_info_icon(self):
        self.api.balloon_user_ok = False
        self.assertTrue(self.tray.notify("t", ""))
        rec = self.ops(w.NIM_MODIFY)[-1]
        self.assertEqual(rec["infoflags"], w.NIIF_INFO)
        self.assertFalse(rec["balloon"])
        self.assertEqual(rec["info"], " ")

    def test_click_opens_panel_once(self):
        for ev in (w.NIN_SELECT, w.WM_LBUTTONUP, w.NIN_SELECT):
            self.post(w.WM_TRAY, 0, ev | (w.ICON_ID << 16))
        self.assertTrue(wait_for(lambda: self.shell.calls))
        time.sleep(0.2)
        self.assertEqual(self.shell.calls, [("invoke", "open_panel")])

    def test_balloon_click(self):
        self.post(w.WM_TRAY, 0, w.NIN_BALLOONUSERCLICK)
        self.assertTrue(wait_for(lambda: self.shell.calls))
        self.assertEqual(self.shell.calls, [("notification_clicked",)])

    def test_context_menu(self):
        self.api.menu_choice = w.FIRST_MENU_ID + 3  # the fourth non-separator item: quit
        wp = ((1000 & 0xFFFF) << 16) | (-5 & 0xFFFF)
        self.post(w.WM_TRAY, wp, w.WM_CONTEXTMENU)
        self.assertTrue(wait_for(lambda: self.shell.calls))
        flags, x, y, hwnd = self.api.track
        self.assertEqual((x, y), (-5, 1000))
        self.assertEqual(flags & (w.TPM_RETURNCMD | w.TPM_RIGHTBUTTON),
                         w.TPM_RETURNCMD | w.TPM_RIGHTBUTTON)
        items = self.api.menu_items
        self.assertEqual(items[0], (w.MF_STRING | w.MF_GRAYED, w.FIRST_MENU_ID, "▶3 ⏳1"))
        self.assertEqual(items[1], (w.MF_SEPARATOR, 0, None))
        self.assertEqual(items[2], (w.MF_STRING, w.FIRST_MENU_ID + 1, "打开面板"))
        self.assertEqual(items[3], (w.MF_STRING | w.MF_GRAYED | w.MF_CHECKED,
                                    w.FIRST_MENU_ID + 2, "开机自动启动"))
        self.assertEqual(items[5], (w.MF_STRING, w.FIRST_MENU_ID + 3, "退出 SLAI 算力面板"))
        self.assertEqual(self.api.default_item, (w.FIRST_MENU_ID + 1, 0))
        self.assertEqual(self.shell.calls, [("invoke", "quit")])
        # WM_NULL was posted after the menu
        self.assertFalse(self.tray._menu_open)

    def test_disabled_item_cannot_be_chosen(self):
        self.api.menu_choice = w.FIRST_MENU_ID + 2  # greyed autostart item
        self.post(w.WM_TRAY, 0, w.WM_CONTEXTMENU)
        self.assertTrue(wait_for(lambda: self.api.track is not None))
        time.sleep(0.1)
        self.assertEqual(self.shell.calls, [])

    def test_taskbar_created(self):
        before = self.ops(w.NIM_ADD)[0]["icon"]
        self.post(0xC123)
        self.assertTrue(wait_for(lambda: len(self.ops(w.NIM_ADD)) == 2))
        self.assertNotIn(before, self.api.live_icons)
        self.assertIn(self.ops(w.NIM_ADD)[1]["icon"], self.api.live_icons)

    def test_stop_cleans_up(self):
        self.tray.stop()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(len(self.ops(w.NIM_DELETE)), 1)
        self.assertEqual(self.api.live_icons, set())  # every icon handle released
        self.assertFalse(self.tray.notify("a", "b"))
        self.assertEqual(w._trays, {})


class TrayEdgeTest(unittest.TestCase):
    def test_retry_when_taskbar_missing(self):
        api, shell = FakeApi(add_ok=False), FakeShell()
        tray, t = run_tray(api, shell)
        self.assertIn((tray._hwnd, w.TIMER_ADD_ICON), api.timers)
        self.assertFalse(tray.notify("a", "b"))
        api.add_ok = True
        api.PostMessageW(tray._hwnd, w.WM_TIMER, w.TIMER_ADD_ICON, 0)
        self.assertTrue(wait_for(lambda: tray.icon_visible))
        self.assertNotIn((tray._hwnd, w.TIMER_ADD_ICON), api.timers)
        tray.stop()
        t.join(5)
        self.assertEqual(api.live_icons, set())

    def test_legacy_version_uses_mouse_messages(self):
        api, shell = FakeApi(version_ok=False), FakeShell()
        tray, t = run_tray(api, shell)
        api.PostMessageW(tray._hwnd, w.WM_TRAY, 0, w.WM_RBUTTONUP)
        self.assertTrue(wait_for(lambda: api.track is not None))
        self.assertEqual(api.track[1:3], (10, 20))
        api.PostMessageW(tray._hwnd, w.WM_TRAY, 0, w.WM_LBUTTONUP)
        self.assertTrue(wait_for(lambda: shell.calls))
        self.assertEqual(shell.calls, [("invoke", "open_panel")])
        tray.stop()
        t.join(5)

    def test_console_handler(self):
        api, shell = FakeApi(console=True), FakeShell()
        tray, t = run_tray(api, shell)
        handler, add = api.ctrl[0]
        self.assertEqual(add, 1)
        self.assertEqual(handler(5), 0)  # CTRL_LOGOFF_EVENT: not ours
        self.assertEqual(handler(w.CTRL_C_EVENT), 1)  # through the real callback thunk
        self.assertEqual(shell.calls, [("quit",)])
        tray.stop()
        t.join(5)
        self.assertEqual(api.ctrl[-1], (handler, 0))

    def test_run_on_another_thread_recreates_window(self):
        w._class_atom = None
        api, shell = FakeApi(), FakeShell()
        tray = w.WinTray(shell, api)
        tray._create()  # this thread
        tray.refresh()
        t = threading.Thread(target=tray.run, daemon=True)
        t.start()
        self.assertTrue(wait_for(lambda: tray._running))
        self.assertEqual(len(api.windows), 2)
        self.assertNotEqual(api.windows[0][1], api.windows[1][1])
        self.assertEqual(tray._hwnd, api.windows[1][0])
        self.assertTrue(tray.notify("a", "b"))
        tray.stop()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(api.live_icons, set())

    def test_stop_before_run_same_thread(self):
        w._class_atom = None
        api, shell = FakeApi(), FakeShell()
        tray = w.WinTray(shell, api)
        tray._create()
        tray.stop()
        done = threading.Event()

        def go():
            tray.run()
            done.set()

        # same thread as the creator: run directly
        go()
        self.assertTrue(done.is_set())
        self.assertEqual(api.live_icons, set())

    def test_stop_from_other_thread_without_loop_removes_icon(self):
        w._class_atom = None
        api, shell = FakeApi(), FakeShell()
        tray = w.WinTray(shell, api)
        tray._create()
        t = threading.Thread(target=tray.stop)
        t.start()
        t.join(5)
        self.assertEqual(len([r for r in api.nid_log if r["op"] == w.NIM_DELETE]), 1)
        self.assertFalse(tray.icon_visible)
        tray.run()  # the owner thread may still run the loop: it ends at once
        self.assertEqual(len([r for r in api.nid_log if r["op"] == w.NIM_DELETE]), 1)
        self.assertEqual(api.live_icons, set())

    def test_stop_before_run_other_thread(self):
        w._class_atom = None
        api, shell = FakeApi(), FakeShell()
        tray = w.WinTray(shell, api)
        tray._create()
        tray.stop()
        t = threading.Thread(target=tray.run, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(api.live_icons, set())


# ------------------------------------------------------------------ module functions

class FakeEnumApi:
    def __init__(self, windows, own_pid=1):
        self.wins = windows  # hwnd -> (title, cls, pid, visible)
        self.own_pid = own_pid

    def GetCurrentProcessId(self):
        return self.own_pid

    def EnumWindows(self, cb, lp):
        for hwnd in self.wins:
            if not cb(hwnd, lp):
                return 0
        return 1

    def IsWindowVisible(self, hwnd):
        return int(self.wins[hwnd][3])

    def GetWindowTextLengthW(self, hwnd):
        return len(self.wins[hwnd][0])

    def GetWindowTextW(self, hwnd, buf, n):
        buf.value = self.wins[hwnd][0][:n - 1]
        return len(buf.value)

    def GetClassNameW(self, hwnd, buf, n):
        buf.value = self.wins[hwnd][1]
        return len(buf.value)

    def GetWindowThreadProcessId(self, hwnd, ppid):
        ppid._obj.value = self.wins[hwnd][2]
        return 7


class ModuleTest(unittest.TestCase):
    def test_find_window(self):
        title = "SLAI 算力面板"
        demo = title + "（演示数据）"
        wins = {
            0x10: ("SLAI 算力面板", "TWizardForm", 9, True),  # not a browser window
            0x11: ("Release SLAI 算力面板 v0.2.0 · example/slai-sensecore-panel · GitHub "
                   "和另外 2 个页面 - 个人 - Microsoft Edge", "Chrome_WidgetWin_1", 9, True),
            0x12: ("总览 · SLAI 算力面板 - Google Chrome", "Chrome_WidgetWin_1", 9, True),
            0x20: ("总览 · SLAI 算力面板", "Chrome_WidgetWin_1", 1, True),  # our own process
            0x30: ("总览 · SLAI 算力面板", "Chrome_WidgetWin_1", 9, False),  # hidden
            0x31: ("总览 · SLAI 算力面板", "Chrome_WidgetWin_1", 8, True),  # another copy's browser
            0x32: ("总览 · " + demo, "Chrome_WidgetWin_1", 9, True),  # a demo window
            0x40: ("总览 · SLAI 算力面板", "Chrome_WidgetWin_1", 9, True),
            0x50: ("SLAI 算力面板", "Chrome_WidgetWin_1", 9, True),
        }
        api = FakeEnumApi(wins)
        self.assertEqual(w.find_window(api, title, {9}), 0x40)
        self.assertEqual(w.find_window(api, title, {9}, class_prefixes=()), 0x10)
        self.assertEqual(w.find_window(api, demo, {9}), 0x32)
        self.assertEqual(w.find_window(api, title, {8}), 0x31)
        # Without a browser of this copy nothing is ever found, whatever is on screen.
        self.assertIsNone(w.find_window(api, title, set()))
        self.assertIsNone(w.find_window(api, title, None))
        self.assertIsNone(w.find_window(api, title, {5}))
        self.assertIsNone(w.find_window(api, "不存在", {9}))
        # A window learned by its handle counts even when its owner is not a PID of ours
        # (the browser was already running and took the window over).
        self.assertEqual(w.find_window(api, title, set(), hwnds={0x40}), 0x40)
        self.assertEqual(w.find_window(api, title, {5}, hwnds={0x40}), 0x40)
        self.assertIsNone(w.find_window(api, title, set(), hwnds={0x99}))

    def test_find_window_skips_foreign_windows(self):
        # The windows the review found raised by mistake: a GitHub release page in Edge
        # (title contains the app name), and a demo copy's panel in another browser process.
        wins = {
            0x11: ("Release SLAI 算力面板 v0.2.0 · GitHub - Microsoft Edge", "Chrome_WidgetWin_1", 9, True),
            0x12: ("总览 · SLAI 算力面板（演示数据）", "Chrome_WidgetWin_1", 9, True),
            0x13: ("总览 · SLAI 算力面板", "Chrome_WidgetWin_1", 12, True),
        }
        api = FakeEnumApi(wins)
        self.assertIsNone(w.find_window(api, "SLAI 算力面板", {9}))
        self.assertIsNone(w.find_window(api, "SLAI 算力面板（演示数据）", {12}))

    def test_app_window_title(self):
        t = "SLAI 算力面板"
        self.assertTrue(w.is_app_window_title(t, t))
        self.assertTrue(w.is_app_window_title("成员 · " + t, t))
        for other in ("安装 - " + t, t + " - Microsoft Edge", "成员 · " + t + " - Google Chrome",
                      "成员 · " + t + "（演示数据）", "x" + t, ""):
            self.assertFalse(w.is_app_window_title(other, t), other)
        self.assertFalse(w.is_app_window_title("成员 · " + t, t + "（演示数据）"))

    def test_dpi_awareness_order(self):
        class A:
            pass
        a = A()
        seen = []
        a.SetProcessDpiAwarenessContext = lambda ctx: seen.append(ctx.value) or 0
        a.SetProcessDpiAwareness = lambda v: seen.append(v) or 0  # S_OK
        a.SetProcessDPIAware = lambda: 1
        self.assertEqual(w.enable_dpi_awareness(a), "per-monitor")
        self.assertEqual(seen, [ctypes.c_void_p(-4).value, 2])
        a.SetProcessDpiAwarenessContext = None
        a.SetProcessDpiAwareness = lambda v: -2147024891  # E_ACCESSDENIED
        self.assertEqual(w.enable_dpi_awareness(a), "system")
        a.SetProcessDPIAware = lambda: 0
        self.assertEqual(w.enable_dpi_awareness(a), "unchanged")
        a.SetProcessDpiAwarenessContext = lambda ctx: 1
        self.assertEqual(w.enable_dpi_awareness(a), "per-monitor-v2")

    @unittest.skipIf(os.name == "nt", "real Windows has these")
    def test_non_windows(self):
        self.assertIsNone(w.create_tray(FakeShell()))
        self.assertIsNone(w.acquire_app_mutex(False))
        self.assertIsNone(w.acquire_app_mutex(True))
        self.assertFalse(w.focus_window("SLAI 算力面板", {9}))
        self.assertFalse(w.allow_set_foreground(123))
        self.assertIsNone(w._api)  # nothing touched a DLL


if __name__ == "__main__":
    unittest.main()
