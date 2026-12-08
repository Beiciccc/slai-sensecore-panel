"""Windows desktop integration through ctypes: the notification-area icon with its menu and
balloons, the named mutex the installer looks for, raising an open panel window, and Ctrl+C
when the shell runs in a console.

No Windows DLL is touched at import time, so the module imports on every system and the tray
logic can be driven by a fake API object in the tests. The structures are declared with
fixed-width ctypes types instead of ctypes.wintypes: LONG, DWORD and WCHAR there follow the
host C ABI and are wider outside Windows, while the fixed widths give the Windows layout (and
the documented sizes) everywhere.
"""

import ctypes
import logging
import os
import queue
import threading
import time

log = logging.getLogger("scpanel.desktop.win32")

# ------------------------------------------------------------------ types and structures

BYTE = ctypes.c_uint8
WORD = ctypes.c_uint16
DWORD = ctypes.c_uint32
UINT = ctypes.c_uint32
INT = ctypes.c_int32
LONG = ctypes.c_int32
BOOL = ctypes.c_int32
WCHAR = ctypes.c_uint16  # one UTF-16 code unit; text is copied in with _set_text
ATOM = WORD
HANDLE = ctypes.c_void_p
HWND = HICON = HMENU = HINSTANCE = HCURSOR = HBRUSH = HMODULE = HANDLE
WPARAM = ctypes.c_size_t  # UINT_PTR: 64 bits on 64-bit Windows
LPARAM = ctypes.c_ssize_t  # LONG_PTR
LRESULT = LPARAM
LPCWSTR = ctypes.c_wchar_p
LPVOID = ctypes.c_void_p

# Callbacks are stdcall on 32-bit Windows; elsewhere (and on x64) the plain C convention is
# the same thing, and CFUNCTYPE keeps the module importable.
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
WNDPROC = _FUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)
WNDENUMPROC = _FUNCTYPE(BOOL, HWND, LPARAM)
HANDLER_ROUTINE = _FUNCTYPE(BOOL, DWORD)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", DWORD), ("Data2", WORD), ("Data3", WORD), ("Data4", BYTE * 8)]


class POINT(ctypes.Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", HWND), ("message", UINT), ("wParam", WPARAM), ("lParam", LPARAM),
                ("time", DWORD), ("pt", POINT)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", UINT), ("style", UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", INT), ("cbWndExtra", INT), ("hInstance", HINSTANCE),
                ("hIcon", HICON), ("hCursor", HCURSOR), ("hbrBackground", HBRUSH),
                ("lpszMenuName", LPCWSTR), ("lpszClassName", LPCWSTR), ("hIconSm", HICON)]


class _TimeoutOrVersion(ctypes.Union):
    _fields_ = [("uTimeout", UINT), ("uVersion", UINT)]


class NOTIFYICONDATAW(ctypes.Structure):
    """The full (Vista and later) layout: 976 bytes on 64-bit Windows, 956 on 32-bit."""

    _anonymous_ = ("u",)
    _fields_ = [("cbSize", DWORD), ("hWnd", HWND), ("uID", UINT), ("uFlags", UINT),
                ("uCallbackMessage", UINT), ("hIcon", HICON), ("szTip", WCHAR * 128),
                ("dwState", DWORD), ("dwStateMask", DWORD), ("szInfo", WCHAR * 256),
                ("u", _TimeoutOrVersion), ("szInfoTitle", WCHAR * 64), ("dwInfoFlags", DWORD),
                ("guidItem", GUID), ("hBalloonIcon", HICON)]


# ------------------------------------------------------------------ constants

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_ENDSESSION = 0x0016
WM_QUIT = 0x0012
WM_CONTEXTMENU = 0x007B
WM_NCDESTROY = 0x0082
WM_TIMER = 0x0113
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_USER = 0x0400
WM_APP = 0x8000
WM_TRAY = WM_APP + 1  # notification-area callback message
WM_WAKE = WM_APP + 2  # requests from other threads are waiting in the queue

NIN_SELECT = WM_USER + 0
NIN_KEYSELECT = WM_USER + 1
NIN_BALLOONUSERCLICK = WM_USER + 5

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIM_SETVERSION = 4
NOTIFYICON_VERSION_4 = 4

NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_INFO = 0x10
NIF_SHOWTIP = 0x80
BASE_FLAGS = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP

NIIF_INFO = 0x01
NIIF_USER = 0x04
NIIF_LARGE_ICON = 0x20

MF_STRING = 0x0000
MF_GRAYED = 0x0001
MF_CHECKED = 0x0008
MF_SEPARATOR = 0x0800

TPM_LEFTALIGN = 0x0000
TPM_RIGHTBUTTON = 0x0002
TPM_RIGHTALIGN = 0x0008
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

SM_CXICON = 11
SM_CYICON = 12
SM_MENUDROPALIGNMENT = 40
SM_CXSMICON = 49
SM_CYSMICON = 50

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
IDI_APPLICATION = 32512

WS_OVERLAPPED = 0x00000000
WS_EX_TOOLWINDOW = 0x00000080
SW_RESTORE = 9
MSGFLT_ALLOW = 1
ASFW_ANY = 0xFFFFFFFF

CTRL_C_EVENT = 0
CTRL_BREAK_EVENT = 1
CTRL_CLOSE_EVENT = 2

DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
PROCESS_PER_MONITOR_DPI_AWARE = 2

MUTEX_NAME = "SCPanelDesktop"  # the installer's AppMutex
MUTEX_NAME_DEMO = "SCPanelDesktopDemo"

CLASS_NAME = "SCPanelTrayWindow"
WINDOW_TITLE = "SCPanel tray"  # never shown; must not look like a panel title (focus_window)
ICON_ID = 1
FIRST_MENU_ID = 100
TIMER_ADD_ICON = 1
ADD_RETRY_MS = 2000
ADD_RETRY_LIMIT = 150  # five minutes: at sign-in the taskbar may come up after the shell
NOTIFY_WAIT = 5.0
ACTIVATE_DEBOUNCE = 0.5  # one click can arrive as several activation events
CLOSE_GRACE = 4.0  # Windows ends the process about five seconds after a console close event

STATE_ICONS = {"normal": "tray.ico", "alert": "tray-alert.ico", "error": "tray-error.ico"}
# Top-level window classes of Chromium-based browsers (Edge, Chrome, Brave) whose app windows
# show the panel. Matching the class too keeps focus_window from raising some other window
# that happens to carry the panel's name, such as the installer's wizard; the process and
# exact-title checks in find_window keep it to this copy's own panel windows.
BROWSER_WINDOW_CLASSES = ("Chrome_WidgetWin_",)

_keepalive = []  # callbacks and handles that must live as long as the process


# ------------------------------------------------------------------ text helpers

def clean_text(text, multiline=False):
    """Text without control characters; with ``multiline`` line breaks are kept."""
    chars = []
    for ch in str(text or ""):
        if ch == "\n" and multiline:
            chars.append(ch)
        elif ch < " " or "\x7f" <= ch <= "\x9f":
            chars.append(" ")
        else:
            chars.append(ch)
    lines = (" ".join(line.split()) for line in "".join(chars).split("\n"))
    return "\n".join(line for line in lines if line)


def utf16_fit(text, limit):
    """``text`` as UTF-16-LE bytes of at most ``limit`` code units, cut with an ellipsis.

    The Win32 limits count UTF-16 units, not Python characters, and a cut must not leave half
    of a surrogate pair behind."""
    data = str(text).encode("utf-16-le", "surrogatepass")
    if len(data) <= 2 * limit:
        return data
    cut = data[:2 * (limit - 1)]
    if len(cut) >= 2 and 0xD8 <= cut[-1] <= 0xDB:  # high surrogate (little-endian high byte)
        cut = cut[:-2]
    return cut + "…".encode("utf-16-le")


def _set_text(struct, name, text):
    """Copy ``text`` into the WCHAR array field ``name``, truncated and NUL-terminated."""
    field = getattr(type(struct), name)
    units = field.size // ctypes.sizeof(WCHAR)
    data = utf16_fit(text, units - 1) + b"\x00\x00"
    ctypes.memmove(ctypes.addressof(struct) + field.offset, data, len(data))


def _get_text(struct, name):
    """Read a WCHAR array field back as a string (used by the tests and for logging)."""
    field = getattr(type(struct), name)
    raw = ctypes.string_at(ctypes.addressof(struct) + field.offset, field.size)
    text = raw.decode("utf-16-le", "surrogatepass")
    return text.split("\x00", 1)[0]


def menu_label(text):
    # "&" marks a keyboard mnemonic and a tab starts the accelerator column.
    return clean_text(text).replace("&", "&&")


def _signed16(value):
    value &= 0xFFFF
    return value - 0x10000 if value >= 0x8000 else value


def _app_name():
    try:
        from .core import APP_NAME  # late: core imports this module
    except ImportError:
        return "SLAI 算力面板"
    return APP_NAME


# ------------------------------------------------------------------ Win32 functions

class _Api:
    """The Win32 functions used here, each with explicit argument and result types.

    Without argtypes ctypes passes Python ints as 32-bit C ints and reads results as ints,
    which truncates handles and LPARAM values on 64-bit Windows. The DLLs are private
    instances so these prototypes cannot clash with other users of ctypes.windll."""

    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)  # Windows 8.1 and later
        except OSError:
            shcore = None
        b = self._bind
        p = ctypes.POINTER

        b(kernel32, "GetModuleHandleW", HMODULE, LPCWSTR)
        b(kernel32, "CreateMutexW", HANDLE, LPVOID, BOOL, LPCWSTR)
        b(kernel32, "GetConsoleWindow", HWND)
        b(kernel32, "SetConsoleCtrlHandler", BOOL, HANDLER_ROUTINE, BOOL)
        b(kernel32, "GetCurrentProcessId", DWORD)

        b(user32, "RegisterClassExW", ATOM, p(WNDCLASSEXW))
        b(user32, "CreateWindowExW", HWND, DWORD, LPCWSTR, LPCWSTR, DWORD, INT, INT, INT, INT,
          HWND, HMENU, HINSTANCE, LPVOID)
        b(user32, "DefWindowProcW", LRESULT, HWND, UINT, WPARAM, LPARAM)
        b(user32, "DestroyWindow", BOOL, HWND)
        b(user32, "GetMessageW", BOOL, p(MSG), HWND, UINT, UINT)
        b(user32, "TranslateMessage", BOOL, p(MSG))
        b(user32, "DispatchMessageW", LRESULT, p(MSG))
        b(user32, "PostMessageW", BOOL, HWND, UINT, WPARAM, LPARAM)
        b(user32, "PostQuitMessage", None, INT)
        b(user32, "RegisterWindowMessageW", UINT, LPCWSTR)
        b(user32, "ChangeWindowMessageFilterEx", BOOL, HWND, UINT, DWORD, LPVOID, optional=True)
        b(user32, "SetTimer", WPARAM, HWND, WPARAM, UINT, LPVOID)
        b(user32, "KillTimer", BOOL, HWND, WPARAM)

        b(user32, "CreatePopupMenu", HMENU)
        b(user32, "AppendMenuW", BOOL, HMENU, UINT, WPARAM, LPCWSTR)
        b(user32, "SetMenuDefaultItem", BOOL, HMENU, UINT, UINT)
        b(user32, "TrackPopupMenuEx", BOOL, HMENU, UINT, INT, INT, HWND, LPVOID)
        b(user32, "DestroyMenu", BOOL, HMENU)
        b(user32, "GetCursorPos", BOOL, p(POINT))

        b(user32, "LoadImageW", HANDLE, HINSTANCE, LPCWSTR, UINT, INT, INT, UINT)
        b(user32, "LoadIconW", HICON, HINSTANCE, LPVOID)  # LPVOID: takes MAKEINTRESOURCE ids
        b(user32, "DestroyIcon", BOOL, HICON)
        b(user32, "GetSystemMetrics", INT, INT)
        b(user32, "GetSystemMetricsForDpi", INT, INT, UINT, optional=True)  # Windows 10 1607
        b(user32, "GetDpiForSystem", UINT, optional=True)  # Windows 10 1607

        b(user32, "SetProcessDpiAwarenessContext", BOOL, HANDLE, optional=True)  # 10 1703
        b(shcore, "SetProcessDpiAwareness", LONG, INT, optional=True)  # returns an HRESULT
        b(user32, "SetProcessDPIAware", BOOL, optional=True)

        b(user32, "EnumWindows", BOOL, WNDENUMPROC, LPARAM)
        b(user32, "IsWindowVisible", BOOL, HWND)
        b(user32, "IsIconic", BOOL, HWND)
        b(user32, "GetWindowTextLengthW", INT, HWND)
        b(user32, "GetWindowTextW", INT, HWND, ctypes.c_wchar_p, INT)
        b(user32, "GetClassNameW", INT, HWND, ctypes.c_wchar_p, INT)
        b(user32, "GetWindowThreadProcessId", DWORD, HWND, p(DWORD))
        b(user32, "ShowWindow", BOOL, HWND, INT)
        b(user32, "SetForegroundWindow", BOOL, HWND)
        b(user32, "AllowSetForegroundWindow", BOOL, DWORD)

        b(shell32, "Shell_NotifyIconW", BOOL, DWORD, p(NOTIFYICONDATAW))

    def _bind(self, dll, name, restype, *argtypes, optional=False):
        fn = getattr(dll, name, None) if dll is not None else None
        if fn is None and not optional:
            raise OSError("%s is not available" % name)
        if fn is not None:
            fn.restype = restype
            fn.argtypes = argtypes
        setattr(self, name, fn)

    @staticmethod
    def last_error():
        return ctypes.get_last_error()


_api_lock = threading.Lock()
_api = None


def _load_api():
    global _api
    with _api_lock:
        if _api is None:
            _api = _Api()
        return _api


def enable_dpi_awareness(api):
    """Opt in to per-monitor DPI scaling so the icon and the menu are drawn sharp.

    Must run before the first window is created. Returns the level that was set, or
    "unchanged" when the process already had one (for example from an exe manifest)."""
    ctx = api.SetProcessDpiAwarenessContext
    if ctx and ctx(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
        return "per-monitor-v2"
    shcore = api.SetProcessDpiAwareness
    if shcore and shcore(PROCESS_PER_MONITOR_DPI_AWARE) == 0:
        return "per-monitor"
    legacy = api.SetProcessDPIAware
    if legacy and legacy():
        return "system"
    return "unchanged"


# ------------------------------------------------------------------ window class

_class_atom = None
_wndproc = None  # the class's window procedure; must outlive every window of the class
_trays = {}  # hwnd -> WinTray


def _dispatch(api, hwnd, msg, wparam, lparam):
    tray = _trays.get(hwnd)
    if tray is not None:
        try:
            result = tray._handle(hwnd, msg, wparam, lparam)
        except Exception:
            log.exception("tray window message %#x failed", msg)
            result = 0 if msg in (WM_TRAY, WM_WAKE) else None
        if result is not None:
            return result
    return api.DefWindowProcW(hwnd, msg, wparam, lparam)


def _register_class(api):
    """Register the hidden window's class once per process."""
    global _class_atom, _wndproc
    if _class_atom:
        return _class_atom
    proc = WNDPROC(lambda hwnd, msg, wparam, lparam: _dispatch(api, hwnd, msg, wparam, lparam))
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = proc
    wc.hInstance = api.GetModuleHandleW(None)
    wc.lpszClassName = CLASS_NAME
    atom = api.RegisterClassExW(ctypes.byref(wc))
    if not atom:
        raise OSError("RegisterClassExW failed (Windows error %d)" % api.last_error())
    _wndproc, _class_atom = proc, atom
    return atom


# ------------------------------------------------------------------ tray icon

class _Request:
    __slots__ = ("kind", "args", "result", "_done")

    def __init__(self, kind, args=()):
        self.kind, self.args, self.result = kind, args, False
        self._done = threading.Event()

    def finish(self, result):
        self.result = bool(result)
        self._done.set()

    def wait(self, timeout):
        return self.result if self._done.wait(timeout) else False


class WinTray:
    """Notification-area icon on a hidden top-level window.

    A message-only window (HWND_MESSAGE) would be simpler but does not receive the
    TaskbarCreated broadcast, so the icon would vanish for good when Explorer restarts.
    The window belongs to the thread that created it, which must also call run();
    refresh, notify and stop may be called from any thread."""

    name = "win32"

    def __init__(self, shell, api):
        self.shell = shell
        self._api = api
        self._hwnd = None
        self._thread_id = None
        self._requests = queue.Queue()
        self._lock = threading.Lock()
        self._refresh_pending = False
        self._closing = False
        self._running = False
        self._done = threading.Event()
        self._added = False
        self._v4 = False
        self._icon = None
        self._icon_owned = False
        self._icon_state = None
        self._balloon_icon = None
        self._tip = ""
        self._taskbar_msg = 0
        self._add_attempts = 0
        self._last_activate = None  # monotonic() has no fixed origin, so no 0.0 here
        self._menu_open = False
        self._ctrl_handler = None

    # -------------------------------------------------------------- public, any thread

    @property
    def icon_visible(self):
        """Whether the icon is in the notification area (False while Explorer is not up)."""
        return self._added

    def diagnostics(self):
        """State worth recording in a self-test report."""
        return {"icon_visible": self._added, "version4": self._v4,
                "icon_from_file": self._icon_owned, "icon_state": self._icon_state,
                "balloon_icon": bool(self._balloon_icon), "running": self._running}

    def refresh(self):
        with self._lock:
            if self._refresh_pending or self._closing:
                return
            self._refresh_pending = True
        self._post(_Request("refresh"))

    def notify(self, title, body):
        """Show a balloon (a toast on Windows 10 and later). Returns whether it was shown."""
        if self._closing or self._hwnd is None:
            return False
        if threading.get_ident() == self._thread_id:
            return self._show_balloon(title, body)
        req = _Request("notify", (title, body))
        if not self._post(req):
            return False
        if not self._running:
            return True  # shown as soon as run() starts
        return req.wait(NOTIFY_WAIT)

    def stop(self):
        with self._lock:
            if self._closing:
                return
            self._closing = True
        if threading.get_ident() == self._thread_id:
            self._destroy()
            return
        if not self._running and self._added:
            # The loop may never run (a quit during start-up), so take the icon away now;
            # Shell_NotifyIcon, unlike DestroyWindow, may be called from any thread.
            self._api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
            self._added = False
        self._post(_Request("stop"))

    def run(self):
        api = self._api
        if self._thread_id != threading.get_ident():
            if self._closing:  # stopped before the loop ever ran
                self._abandon_window()
                self._done.set()
                return
            self._move_to_current_thread()
        self._install_console_handler()
        self._running = True
        msg = MSG()
        try:
            while True:
                r = api.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0:
                    break  # WM_QUIT
                if r == -1:
                    log.error("GetMessageW failed (Windows error %d)", api.last_error())
                    break
                api.TranslateMessage(ctypes.byref(msg))
                api.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._running = False
            self._closing = True
            if self._hwnd is not None:  # left through a stray WM_QUIT: still tidy up
                self._destroy()
            self._remove_console_handler()
            self._fail_pending()
            self._done.set()

    # -------------------------------------------------------------- set-up

    def _create(self):
        api = self._api
        _register_class(api)
        hwnd = api.CreateWindowExW(WS_EX_TOOLWINDOW, CLASS_NAME, WINDOW_TITLE, WS_OVERLAPPED,
                                   0, 0, 0, 0, None, None, api.GetModuleHandleW(None), None)
        if not hwnd:
            raise OSError("CreateWindowExW failed (Windows error %d)" % api.last_error())
        self._hwnd = hwnd
        self._thread_id = threading.get_ident()
        _trays[hwnd] = self
        self._taskbar_msg = api.RegisterWindowMessageW("TaskbarCreated") or 0
        if self._taskbar_msg and api.ChangeWindowMessageFilterEx:
            # Lets the broadcast through when the panel runs elevated (UIPI).
            api.ChangeWindowMessageFilterEx(hwnd, self._taskbar_msg, MSGFLT_ALLOW, None)
        self._tip = self._read_tooltip()
        self._release_icon(self._swap_icon(self._read_state(), force=True))
        self._load_balloon_icon()
        if not self._add_or_retry():
            log.info("notification area not ready; retrying every %d ms", ADD_RETRY_MS)

    def _abandon_window(self):
        # A window can only be destroyed by its own thread: remove the icon, free the icons
        # and ask the old window to close itself should its thread ever pump messages.
        old = self._hwnd
        if old is None:
            return
        self._cleanup(old)
        _trays.pop(old, None)
        self._api.PostMessageW(old, WM_CLOSE, 0, 0)
        self._hwnd = None

    def _move_to_current_thread(self):
        # run() was called on another thread than create_tray(): that window would never see
        # its messages here, so drop it and build a new one owned by this thread.
        log.warning("tray loop started on another thread than the tray; recreating its window")
        pending = []
        while True:  # _cleanup fails waiting requests; keep them for the new window
            try:
                pending.append(self._requests.get_nowait())
            except queue.Empty:
                break
        self._abandon_window()
        for req in pending:
            self._requests.put(req)
        self._create()
        self._api.PostMessageW(self._hwnd, WM_WAKE, 0, 0)

    def _install_console_handler(self):
        api = self._api
        if self._ctrl_handler is not None or not api.GetConsoleWindow():
            return  # no console (windowed exe or pythonw): nothing to catch

        def handler(event):
            if event not in (CTRL_C_EVENT, CTRL_BREAK_EVENT, CTRL_CLOSE_EVENT):
                return 0
            log.info("console control event %d: quitting", event)
            self._call("quit")
            if event == CTRL_CLOSE_EVENT:
                # The process ends when this returns; give the shutdown a moment to finish.
                deadline = time.monotonic() + CLOSE_GRACE
                self._done.wait(CLOSE_GRACE)
                time.sleep(max(0.0, min(1.0, deadline - time.monotonic())))
            return 1

        callback = HANDLER_ROUTINE(handler)
        if api.SetConsoleCtrlHandler(callback, 1):
            self._ctrl_handler = callback
            _keepalive.append(callback)  # the console may call it from its own thread later

    def _remove_console_handler(self):
        if self._ctrl_handler is not None:
            self._api.SetConsoleCtrlHandler(self._ctrl_handler, 0)

    # -------------------------------------------------------------- shell state

    def _read_state(self):
        try:
            state = self.shell.icon_state()
        except Exception:
            log.exception("icon_state failed")
            return "error"
        return state if state in STATE_ICONS else "normal"

    def _read_tooltip(self):
        try:
            text = self.shell.tooltip()
        except Exception:
            log.exception("tooltip failed")
            text = _app_name()
        return clean_text(text, multiline=True)

    def _tray_icon_path(self, state):
        try:
            return self.shell.icon_path(state, "ico")
        except Exception:
            icons = getattr(self.shell, "icons_dir", None)
            return os.path.join(icons, STATE_ICONS[state]) if icons else None

    def _call(self, name, *args):
        try:
            getattr(self.shell, name)(*args)
        except Exception:
            log.exception("tray action %s failed", name)

    def _spawn(self, name, *args):
        # Menu and click handlers must not block the message loop (the menu, the icon and
        # balloons all stop responding while it waits).
        threading.Thread(target=self._call, args=(name,) + args, name="tray-action",
                         daemon=True).start()

    # -------------------------------------------------------------- icons

    def _icon_size(self, large):
        api = self._api
        mx, my = (SM_CXICON, SM_CYICON) if large else (SM_CXSMICON, SM_CYSMICON)
        dpi = api.GetDpiForSystem() if api.GetDpiForSystem else 0
        if dpi and api.GetSystemMetricsForDpi:
            cx, cy = api.GetSystemMetricsForDpi(mx, dpi), api.GetSystemMetricsForDpi(my, dpi)
        else:
            cx, cy = api.GetSystemMetrics(mx), api.GetSystemMetrics(my)
        default = 32 if large else 16
        return cx or default, cy or default

    def _load_icon_file(self, path, large):
        if not path or not os.path.isfile(path):
            log.warning("icon file missing: %s", path)
            return None
        cx, cy = self._icon_size(large)
        handle = self._api.LoadImageW(None, path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        if not handle:
            log.warning("LoadImageW failed for %s (Windows error %d)", path,
                        self._api.last_error())
        return handle or None

    def _swap_icon(self, state, force=False):
        """Load the icon for ``state``; returns the previous (handle, owned) to release."""
        if not force and self._icon and state == self._icon_state:
            return None
        handle = self._load_icon_file(self._tray_icon_path(state), large=False)
        owned = bool(handle)
        if not handle:
            handle = self._api.LoadIconW(None, IDI_APPLICATION)  # shared: never destroyed
        old = (self._icon, self._icon_owned)
        self._icon, self._icon_owned, self._icon_state = handle, owned, state
        return old

    def _release_icon(self, old):
        if old and old[0] and old[1]:
            self._api.DestroyIcon(old[0])

    def _load_balloon_icon(self):
        if self._balloon_icon:
            self._api.DestroyIcon(self._balloon_icon)
            self._balloon_icon = None
        icons = getattr(self.shell, "icons_dir", None)
        if icons:
            self._balloon_icon = self._load_icon_file(os.path.join(icons, "app.ico"), large=True)

    # -------------------------------------------------------------- Shell_NotifyIcon

    def _nid(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = ICON_ID
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._icon
        _set_text(nid, "szTip", self._tip)
        return nid

    def _add_icon(self):
        api = self._api
        nid = self._nid(BASE_FLAGS)
        if not api.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            # TaskbarCreated also arrives when only the DPI changed and the icon still exists.
            if not api.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)):
                self._added = False
                return False
        nid.uVersion = NOTIFYICON_VERSION_4
        # Version 4: clicks arrive as NIN_SELECT / WM_CONTEXTMENU with the menu position.
        self._v4 = bool(api.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(nid)))
        self._added = True
        return True

    def _add_or_retry(self):
        """Add the icon, or retry on a timer (at sign-in Explorer may not be up yet)."""
        if self._add_icon():
            self._api.KillTimer(self._hwnd, TIMER_ADD_ICON)
            return True
        self._add_attempts = 0
        self._api.SetTimer(self._hwnd, TIMER_ADD_ICON, ADD_RETRY_MS, None)
        return False

    def _update_icon(self):
        if not self._added:
            return False
        # NIF_SHOWTIP goes with every update: without it version 4 hides the standard tooltip.
        if self._api.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid(BASE_FLAGS))):
            return True
        self._added = False  # the icon is gone; put it back
        return self._add_or_retry()

    def _show_balloon(self, title, body):
        if not self._added:
            return False
        api = self._api
        nid = self._nid(BASE_FLAGS | NIF_INFO)
        _set_text(nid, "szInfoTitle", clean_text(title))
        _set_text(nid, "szInfo", clean_text(body, multiline=True) or " ")  # empty hides it
        if self._balloon_icon:
            nid.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON
            nid.hBalloonIcon = self._balloon_icon
            if api.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)):
                return True
        nid.dwInfoFlags = NIIF_INFO
        nid.hBalloonIcon = None
        return bool(api.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))

    def _refresh_now(self):
        self._tip = self._read_tooltip()
        old = self._swap_icon(self._read_state())
        self._update_icon()
        self._release_icon(old)  # only after the shell switched to the new handle

    def _on_taskbar_created(self):
        # Explorer restarted (the icon is gone) or the taskbar DPI changed (it is the wrong
        # size): reload the icons at the current size and add the icon again.
        state = self._icon_state or self._read_state()
        old = self._swap_icon(state, force=True)
        self._load_balloon_icon()
        self._add_or_retry()
        self._release_icon(old)

    # -------------------------------------------------------------- window procedure

    def _handle(self, hwnd, msg, wparam, lparam):
        """Handle a message for the tray window; None means DefWindowProcW."""
        if msg == WM_TRAY:
            self._on_tray_event(lparam & 0xFFFF, wparam)
            return 0
        if msg == WM_WAKE:
            self._drain()
            return 0
        if self._taskbar_msg and msg == self._taskbar_msg:
            self._on_taskbar_created()
            return 0
        if msg == WM_TIMER and wparam == TIMER_ADD_ICON:
            self._add_attempts += 1
            if self._add_icon() or self._add_attempts >= ADD_RETRY_LIMIT:
                self._api.KillTimer(hwnd, TIMER_ADD_ICON)
                if not self._added:
                    log.warning("notification area still unavailable; waiting for Explorer")
            return 0
        if msg == WM_ENDSESSION:
            if wparam:  # signing out or shutting down
                self._spawn("quit")
            return 0
        if msg == WM_CLOSE:
            self._destroy()
            return 0
        if msg == WM_DESTROY:
            self._cleanup(hwnd)
            self._api.PostQuitMessage(0)
            return 0
        if msg == WM_NCDESTROY:
            _trays.pop(hwnd, None)
            if self._hwnd == hwnd:
                self._hwnd = None
        return None

    def _on_tray_event(self, event, wparam):
        if event in (NIN_SELECT, NIN_KEYSELECT) or (event == WM_LBUTTONUP and not self._v4):
            now = time.monotonic()
            last = self._last_activate
            if last is None or now - last >= ACTIVATE_DEBOUNCE:
                self._last_activate = now
                self._spawn("invoke", "open_panel")
        elif event == WM_CONTEXTMENU:
            # Version 4 passes the anchor point (screen coordinates, may be negative).
            self._show_menu(_signed16(wparam), _signed16(wparam >> 16))
        elif event == WM_RBUTTONUP and not self._v4:
            pt = POINT()
            self._api.GetCursorPos(ctypes.byref(pt))
            self._show_menu(pt.x, pt.y)
        elif event == NIN_BALLOONUSERCLICK:
            self._spawn("notification_clicked")

    def _drain(self):
        refresh, notes, stop = False, [], False
        while True:
            try:
                req = self._requests.get_nowait()
            except queue.Empty:
                break
            if req.kind == "refresh":
                refresh = True
            elif req.kind == "notify":
                notes.append(req)
            elif req.kind == "stop":
                stop = True
        if refresh:
            with self._lock:
                self._refresh_pending = False
            if not stop:
                self._refresh_now()
        for req in notes:
            req.finish(False if stop else self._show_balloon(*req.args))
        if stop:
            self._destroy()

    def _fail_pending(self):
        while True:
            try:
                req = self._requests.get_nowait()
            except queue.Empty:
                return
            req.finish(False)

    def _post(self, req):
        self._requests.put(req)
        hwnd = self._hwnd
        if hwnd is None:
            return False
        return bool(self._api.PostMessageW(hwnd, WM_WAKE, 0, 0))

    def _destroy(self):
        if self._hwnd is not None:
            self._api.DestroyWindow(self._hwnd)  # WM_DESTROY does the cleanup

    def _cleanup(self, hwnd):
        api = self._api
        api.KillTimer(hwnd, TIMER_ADD_ICON)
        if self._added:
            api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
            self._added = False
        self._release_icon((self._icon, self._icon_owned))
        self._icon, self._icon_owned, self._icon_state = None, False, None
        if self._balloon_icon:
            api.DestroyIcon(self._balloon_icon)
            self._balloon_icon = None
        self._fail_pending()

    # -------------------------------------------------------------- menu

    def _fill_menu(self, hmenu, items):
        """Append ``items`` (core.MenuItem) to ``hmenu``; returns {command id: action}."""
        api = self._api
        actions = {}
        next_id = FIRST_MENU_ID
        for item in items:
            if item.kind == "separator":
                api.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                continue
            usable = item.kind == "action" and bool(item.action) and bool(item.enabled)
            flags = MF_STRING if usable else MF_STRING | MF_GRAYED
            if item.checked:
                flags |= MF_CHECKED
            api.AppendMenuW(hmenu, flags, next_id, menu_label(item.label))
            if usable:
                actions[next_id] = item.action
                if item.default:
                    api.SetMenuDefaultItem(hmenu, next_id, 0)
            next_id += 1
        return actions

    def _show_menu(self, x, y):
        if self._menu_open:
            return
        api = self._api
        try:
            items = list(self.shell.menu())
        except Exception:
            log.exception("menu failed")
            return
        hmenu = api.CreatePopupMenu()
        if not hmenu:
            return
        self._menu_open = True
        try:
            actions = self._fill_menu(hmenu, items)
            # Without the foreground the menu would not close when the user clicks elsewhere.
            api.SetForegroundWindow(self._hwnd)
            align = TPM_RIGHTALIGN if api.GetSystemMetrics(SM_MENUDROPALIGNMENT) else TPM_LEFTALIGN
            flags = align | TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY
            cmd = api.TrackPopupMenuEx(hmenu, flags, x, y, self._hwnd, None)
            api.PostMessageW(self._hwnd, WM_NULL, 0, 0)  # lets the menu dismiss properly
        finally:
            api.DestroyMenu(hmenu)
            self._menu_open = False
        action = actions.get(cmd)
        if action:
            self._spawn("invoke", action)


# ------------------------------------------------------------------ public functions

def create_tray(shell):
    """The notification-area icon for ``shell``, or None when it cannot be set up."""
    if os.name != "nt":
        return None
    try:
        api = _load_api()
        level = enable_dpi_awareness(api)
        log.info("DPI awareness: %s", level)
        tray = WinTray(shell, api)
        tray._create()
    except Exception:
        log.exception("Windows tray icon unavailable; running without it")
        return None
    return tray


def acquire_app_mutex(demo=False):
    """Create the named mutex the installer checks (AppMutex) to see that the app is running.

    The handle stays open until the process exits, which releases it."""
    if os.name != "nt":
        return None
    try:
        api = _load_api()
        handle = api.CreateMutexW(None, 0, MUTEX_NAME_DEMO if demo else MUTEX_NAME)
    except Exception:
        log.exception("CreateMutexW failed")
        return None
    if not handle:
        log.warning("CreateMutexW failed (Windows error %d)", api.last_error())
        return None
    _keepalive.append(handle)
    return handle


def _window_class(api, hwnd):
    buf = ctypes.create_unicode_buffer(256)
    n = api.GetClassNameW(hwnd, buf, 256)
    return buf.value if n > 0 else ""


def is_app_window_title(text, title):
    """True for the title of a panel app window: ``title`` alone, or "<page> · <title>".

    An ordinary browser window ends in " - Microsoft Edge" and the like, so a tab whose page
    merely mentions the panel (a release page, a search) never matches; neither does a demo
    copy's window for a real copy, because the demo title ends in its own mark."""
    return text == title or text.endswith(" · " + title)


def _panel_windows(api, title, class_prefixes=BROWSER_WINDOW_CLASSES):
    """(hwnd, pid) of the visible top-level windows of other processes, in Z order, whose
    title is a panel title for ``title`` and whose window class starts with one of
    ``class_prefixes`` (any class when empty)."""
    own_pid = api.GetCurrentProcessId()
    prefixes = tuple(class_prefixes or ())
    found = []

    def visit(hwnd, _lparam):
        try:
            if not api.IsWindowVisible(hwnd):
                return 1
            length = api.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return 1
            buf = ctypes.create_unicode_buffer(length + 1)
            api.GetWindowTextW(hwnd, buf, length + 1)
            if not is_app_window_title(buf.value, title):
                return 1
            if prefixes and not _window_class(api, hwnd).startswith(prefixes):
                return 1
            pid = DWORD(0)
            api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != own_pid:
                found.append((hwnd, pid.value))
            return 1
        except Exception:
            log.debug("window enumeration step failed", exc_info=True)
            return 1

    callback = WNDENUMPROC(visit)
    api.EnumWindows(callback, 0)
    return found


def find_window(api, title, pids, class_prefixes=BROWSER_WINDOW_CLASSES, hwnds=()):
    """The first panel window (see _panel_windows) that this copy opened: one whose handle
    is in ``hwnds`` (windows seen appearing after this copy started the browser) or whose
    owner is in ``pids`` (browser processes this copy started). None when both are empty."""
    pids = frozenset(pids or ())
    hwnds = frozenset(hwnds or ())
    if not pids and not hwnds:
        return None
    for hwnd, pid in _panel_windows(api, title, class_prefixes):
        if hwnd in hwnds or pid in pids:
            return hwnd
    return None


def panel_windows(title, class_prefixes=BROWSER_WINDOW_CLASSES):
    """Handles of the panel windows titled for ``title`` that are open now (empty elsewhere
    than Windows, or on any error)."""
    if os.name != "nt" or not title:
        return frozenset()
    try:
        return frozenset(hwnd for hwnd, _pid in _panel_windows(_load_api(), title, class_prefixes))
    except Exception:
        log.debug("could not list the panel windows", exc_info=True)
        return frozenset()


def focus_window(title, pids, class_prefixes=BROWSER_WINDOW_CLASSES, hwnds=()):
    """Bring this copy's panel window (see find_window) to the front.

    Returns whether such a window exists; Windows may still refuse the foreground (it then
    flashes the taskbar button), which is not worth opening a second window for."""
    if os.name != "nt" or not title or not (pids or hwnds):
        return False
    try:
        api = _load_api()
        hwnd = find_window(api, title, pids, class_prefixes, hwnds=hwnds)
        if hwnd is None:
            return False
        if api.IsIconic(hwnd):
            api.ShowWindow(hwnd, SW_RESTORE)
        if not api.SetForegroundWindow(hwnd):
            log.info("Windows kept the panel window in the background")
        return True
    except Exception:
        log.exception("focus_window failed")
        return False


def allow_set_foreground(pid=None):
    """Let process ``pid`` (default: any) take the foreground with the next activation.

    A process may only raise its windows while the user is interacting with it; a second
    launch that forwards "show" to the running copy can hand its permission over with this."""
    if os.name != "nt":
        return False
    try:
        api = _load_api()
        return bool(api.AllowSetForegroundWindow(ASFW_ANY if pid is None else int(pid)))
    except Exception:
        log.debug("AllowSetForegroundWindow failed", exc_info=True)
        return False
