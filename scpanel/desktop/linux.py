"""Linux desktop integration: an AppIndicator tray icon (optional PyGObject) and notify-send.

PyGObject is optional. Without it, or without a graphical session or an AppIndicator library,
``create_tray`` returns None and the shell runs without a tray icon. Nothing here imports gi at
module level, so the module imports cleanly everywhere and the tests can inject a fake gi.
"""

import importlib
import logging
import os
import shutil
import subprocess
import sys
import threading

log = logging.getLogger("scpanel.desktop.linux")

INDICATOR_ID = "slai-panel"
# MenuItem has no "checkable" flag (plain items carry checked=False), but a GTK menu needs a
# CheckMenuItem from the start to show a check box, so the actions that toggle a setting are
# named here. Any other item whose checked is true gets a check box as well.
CHECK_ACTIONS = frozenset(["toggle_autostart"])
# Ayatana is what current Debian, Ubuntu and Fedora ship; the Canonical library is the older one.
INDICATOR_NAMESPACES = ("AyatanaAppIndicator3", "AppIndicator3")
NOTIFY_TIMEOUT = 30
TITLE_LIMIT = 120
BODY_LIMIT = 240


def _app_name():
    # Imported late: core imports this module, and a module-level import would be circular.
    from .core import APP_NAME
    return APP_NAME


def clean_text(text, limit):
    """Single-line text without control characters, cut to ``limit`` characters."""
    text = "".join(" " if ch < " " or "\x7f" <= ch <= "\x9f" else ch for ch in str(text or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ------------------------------------------------------------------ notifications

def notify_send_command(exe, title, body, icon_path=None):
    """notify-send arguments; "--" stops a title that starts with "-" from reading as an option."""
    cmd = [exe, "-a", _app_name()]
    if icon_path and os.path.isfile(icon_path):
        cmd += ["-i", icon_path]
    return cmd + ["--", clean_text(title, TITLE_LIMIT), clean_text(body, BODY_LIMIT)]


def _reap(proc):
    """Wait for notify-send so it does not linger as a zombie, and log why it failed."""
    try:
        _, err = proc.communicate(timeout=NOTIFY_TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        log.warning("notify-send did not finish within %d s", NOTIFY_TIMEOUT)
        return
    except (OSError, ValueError) as e:
        log.warning("notify-send failed: %s", e)
        return
    if proc.returncode:
        detail = (err or b"").decode("utf-8", "replace").strip().splitlines()
        log.warning("notify-send exited with %s: %s", proc.returncode, detail[0] if detail else "")


def _send_with_notify_send(title, body, icon_path):
    exe = shutil.which("notify-send")
    if not exe:
        return False
    try:
        proc = subprocess.Popen(notify_send_command(exe, title, body, icon_path),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, close_fds=True)
    except (OSError, ValueError) as e:
        log.warning("cannot start notify-send: %s", e)
        return False
    threading.Thread(target=_reap, args=(proc,), name="notify-send", daemon=True).start()
    return True


def _send_with_libnotify(title, body, icon_path):
    """Fallback through gi.repository.Notify (systems with the typelib but no notify-send)."""
    try:
        import gi
        gi.require_version("Notify", "0.7")
        from gi.repository import Notify
    except (ImportError, ValueError, AttributeError):
        return False
    try:
        if not Notify.is_initted() and not Notify.init(_app_name()):
            return False
        icon = icon_path if icon_path and os.path.isfile(icon_path) else None
        note = Notify.Notification.new(clean_text(title, TITLE_LIMIT),
                                       clean_text(body, BODY_LIMIT), icon)
        return bool(note.show())
    except Exception as e:  # GLib.Error when no notification service is running
        log.warning("libnotify failed: %s", e)
        return False


def send_notification(title, body, icon_path=None):
    """Show a desktop notification; True if it was handed to notify-send or libnotify."""
    if _send_with_notify_send(title, body, icon_path):
        return True
    if _send_with_libnotify(title, body, icon_path):
        return True
    log.info("notification not shown (no notify-send or libnotify): %s", clean_text(title, 80))
    return False


# ------------------------------------------------------------------ tray icon

def _init_ok(result):
    # Gtk.init_check returns (ok, argv) through PyGObject and a plain bool in some versions.
    return bool(result[0] if isinstance(result, tuple) else result)


def load_gi():
    """Return (Gtk, GLib, AppIndicator module) or None when the tray cannot be shown."""
    try:
        import gi
    except ImportError:
        log.info("PyGObject (gi) is not installed; running without a tray icon")
        return None
    try:
        gi.require_version("Gtk", "3.0")
    except (ValueError, AttributeError) as e:
        log.info("GTK 3 is not available (%s); running without a tray icon", e)
        return None
    indicator = None
    for namespace in INDICATOR_NAMESPACES:
        try:
            gi.require_version(namespace, "0.1")
            indicator = importlib.import_module("gi.repository." + namespace)
            break
        except (ValueError, ImportError, RuntimeError) as e:
            log.debug("%s not available: %s", namespace, e)
    if indicator is None:
        log.info("no AppIndicator library; running without a tray icon")
        return None
    try:
        from gi.repository import GLib, Gtk
    except (ImportError, RuntimeError) as e:
        log.info("cannot load GTK (%s); running without a tray icon", e)
        return None
    # A DISPLAY that points nowhere (a stale SSH forward, say) passes the environment check
    # but GTK cannot open it; widgets created then would only print warnings.
    try:
        if not _init_ok(Gtk.init_check(sys.argv[:1] or [INDICATOR_ID])):
            log.info("GTK cannot open the display; running without a tray icon")
            return None
    except Exception as e:
        log.info("GTK initialisation failed (%s); running without a tray icon", e)
        return None
    return Gtk, GLib, indicator


def create_tray(shell, env=None):
    """IndicatorTray for ``shell``, or None (no graphical session, no gi, no indicator library).

    Call it on the thread that will call ``run()``: GTK objects belong to that thread.
    """
    env = os.environ if env is None else env
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        log.info("no graphical session (DISPLAY and WAYLAND_DISPLAY unset); "
                 "running without a tray icon")
        return None
    modules = load_gi()
    if modules is None:
        return None
    try:
        return IndicatorTray(shell, *modules)
    except Exception:
        log.warning("cannot create the tray icon; running without it", exc_info=True)
        return None


def is_check_item(item):
    return item.kind == "action" and (item.action in CHECK_ACTIONS or bool(item.checked))


def _shape(items):
    """What decides whether menu widgets can be reused: kinds, actions, check boxes, default."""
    return tuple((it.kind, it.action, is_check_item(it), bool(it.default)) for it in items)


class IndicatorTray:
    """Tray icon through libayatana-appindicator (or libappindicator) and a GTK menu.

    GTK is single-threaded: refresh() and stop() may be called from any thread and only queue
    work for the main loop with GLib.idle_add. Menu actions run on a worker thread so a slow
    action (restarting the backend, say) never freezes the menu.
    """

    name = "appindicator"

    def __init__(self, shell, gtk, glib, appindicator):
        self.shell = shell
        self._gtk = gtk
        self._glib = glib
        self._ai = appindicator
        self._lock = threading.Lock()
        self._pending = False
        self._stopped = False
        self._building = False  # set while widgets are changed in code, so signals are ignored
        self._icon = None
        self._label = None
        self._items = None
        self._shape = None
        self._widgets = []
        self._menu = None
        state = shell.icon_state()
        indicator = appindicator.Indicator.new(
            INDICATOR_ID, shell.icon_path(state, kind="png"),
            appindicator.IndicatorCategory.APPLICATION_STATUS)
        indicator.set_title(_app_name())
        self._indicator = indicator
        self._apply()
        indicator.set_status(appindicator.IndicatorStatus.ACTIVE)
        try:
            indicator.connect("connection-changed", self._on_connection_changed)
        except (AttributeError, TypeError):
            pass  # older libraries do not have the signal; it is only used for logging

    # ---------------------------------------------------------- tray protocol

    def run(self):
        """Run the GTK main loop on the calling thread until stop()."""
        self._gtk.main()

    def refresh(self):
        """Re-read the shell's title, icon and menu on the main loop (coalesced)."""
        with self._lock:
            if self._pending or self._stopped:
                return
            self._pending = True
        self._glib.idle_add(self._refresh_idle)

    def notify(self, title, body):
        # notify-send and libnotify do not touch GTK, so this runs on the caller's thread: the
        # caller gets a real result and a slow notification service never stalls the menu.
        return send_notification(title, body, self._notification_icon())

    def stop(self):
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
        self._glib.idle_add(self._stop_idle)

    # ---------------------------------------------------------- main loop side

    def _refresh_idle(self):
        with self._lock:
            self._pending = False
            stopped = self._stopped
        if not stopped:
            try:
                self._apply()
            except Exception:
                log.warning("tray refresh failed", exc_info=True)
        return False  # one-shot idle source

    def _stop_idle(self):
        try:
            self._indicator.set_status(self._ai.IndicatorStatus.PASSIVE)
        except Exception:
            pass  # the icon goes away with the process anyway
        self._gtk.main_quit()
        return False

    def _apply(self):
        shell = self.shell
        state = shell.icon_state()
        icon = (shell.icon_path(state, kind="png"), self._icon_description(state))
        if icon != self._icon:
            self._indicator.set_icon_full(*icon)
            self._icon = icon
        label = shell.title() or ""
        if label != self._label:
            # The guide string sizes the label slot on some panels; an empty one lets it follow
            # the text, which is short ("▶3 ⏳1") anyway.
            self._indicator.set_label(label, "")
            self._label = label
        self._sync_menu(tuple(shell.menu()))

    def _icon_description(self, state):
        name = _app_name()
        if state == "alert":
            return name + "：有事要留意"
        if state == "error":
            return name + "：出错"
        return name

    def _notification_icon(self):
        icons_dir = getattr(self.shell, "icons_dir", None)
        if icons_dir:
            path = os.path.join(icons_dir, "app-128.png")
            if os.path.isfile(path):
                return path
        return self.shell.icon_path("normal", kind="png")

    # ---------------------------------------------------------- menu

    def _sync_menu(self, items):
        if items == self._items:
            return
        # Replacing the menu while it is open closes it, and the status lines change every few
        # seconds, so widgets are updated in place unless the menu's layout changed.
        if self._menu is not None and _shape(items) == self._shape:
            self._update_menu(items)
        else:
            self._build_menu(items)
        self._items = items

    def _build_menu(self, items):
        gtk = self._gtk
        menu = gtk.Menu()
        widgets = []
        default_widget = None
        self._building = True
        try:
            for item in items:
                widget = self._make_widget(item)
                menu.append(widget)
                widgets.append(widget)
                if item.kind == "action" and item.default and default_widget is None:
                    default_widget = widget
        finally:
            self._building = False
        menu.show_all()
        # Clear the middle-click target first. set_menu checks whether the current target
        # belongs to the new menu by walking up from it; the old menu has no attach widget,
        # so libayatana-appindicator ends up calling gtk_widget_get_parent(NULL) and logs a
        # Gtk-CRITICAL on every rebuild (fatal under G_DEBUG=fatal-criticals). Setting the new
        # target before set_menu fails the same way, so it is set afterwards.
        try:
            self._indicator.set_secondary_activate_target(None)
        except AttributeError:
            pass
        self._indicator.set_menu(menu)
        if default_widget is not None:
            try:
                # Middle click on the icon runs the default item ("打开面板"); a left click
                # always opens the menu with AppIndicator.
                self._indicator.set_secondary_activate_target(default_widget)
            except AttributeError:
                pass
        old = self._menu
        self._menu, self._widgets, self._shape = menu, widgets, _shape(items)
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass

    def _make_widget(self, item):
        gtk = self._gtk
        if item.kind == "separator":
            return gtk.SeparatorMenuItem()
        if is_check_item(item):
            widget = gtk.CheckMenuItem(label=item.label)
            widget.set_active(bool(item.checked))
        else:
            widget = gtk.MenuItem(label=item.label)
        widget.set_sensitive(item.kind == "action" and bool(item.enabled))
        if item.kind == "action" and item.action:
            widget.connect("activate", self._on_activate, item.action)
        return widget

    def _update_menu(self, items):
        old_items = self._items or ()
        self._building = True
        try:
            for index, item in enumerate(items):
                if item.kind == "separator":
                    continue
                widget = self._widgets[index]
                old = old_items[index] if index < len(old_items) else None
                if old is None or old.label != item.label:
                    widget.set_label(item.label)
                if old is None or bool(old.enabled) != bool(item.enabled):
                    widget.set_sensitive(item.kind == "action" and bool(item.enabled))
                # Compared with the widget, not the old item: a click flips a check box before
                # the action has run, and the action may fail.
                if is_check_item(item) and bool(widget.get_active()) != bool(item.checked):
                    widget.set_active(bool(item.checked))
        finally:
            self._building = False

    def _on_activate(self, widget, action):
        if self._building:
            return  # set_active() from code also emits "activate"
        if action is None:
            return
        if self._items is not None and any(
                it.action == action and is_check_item(it) for it in self._items):
            # GTK has already flipped the check box; force the next refresh to compare it with
            # the real state, which the action may or may not have changed.
            self._items = None
        threading.Thread(target=self._invoke, args=(action,), name="tray-action",
                         daemon=True).start()

    def _invoke(self, action):
        try:
            self.shell.invoke(action)
        except Exception:
            log.warning("tray action %s failed", action, exc_info=True)
        finally:
            self.refresh()

    def _on_connection_changed(self, indicator, connected):
        if connected:
            log.info("tray icon registered with the desktop's status area")
        else:
            log.warning("no StatusNotifier host is running, so the tray icon is not visible "
                        "(on GNOME enable the AppIndicator extension)")
