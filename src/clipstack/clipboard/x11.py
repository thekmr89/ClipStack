"""X11 event-driven clipboard backend (GTK4 GdkX11 / XFixes + xdotool)."""

from __future__ import annotations

import ctypes
import logging
import re
import shutil
import subprocess
import time
from collections.abc import Callable

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib  # noqa: E402

from clipstack.clipboard.base import ClipboardBackend, ClipboardCapture, PasteResult  # noqa: E402
from clipstack.clipboard.gdk_helpers import GdkClipboardReader, set_gdk_clipboard_item  # noqa: E402
from clipstack.config import Settings  # noqa: E402
from clipstack.storage import ClipboardItem  # noqa: E402

logger = logging.getLogger(__name__)

_TERMINAL_CLASSES = frozenset(
    {
        "gnome-terminal",
        "gnome-terminal-server",
        "org.gnome.terminal",
        "tilix",
        "kitty",
        "alacritty",
        "wezterm",
        "terminator",
        "konsole",
        "xterm",
        "urxvt",
        "foot",
    }
)


class _XSelectionEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("requestor", ctypes.c_ulong),
        ("selection", ctypes.c_ulong),
        ("target", ctypes.c_ulong),
        ("property", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xselection", _XSelectionEvent),
        ("pad", ctypes.c_long * 24),
    ]


class _X11TargetsInspector:
    """Queries raw X11 CLIPBOARD TARGETS atoms (including x-kde-passwordManagerHint)."""

    def __init__(self) -> None:
        self._x11 = ctypes.CDLL("libX11.so.6")
        self._x11.XOpenDisplay.restype = ctypes.c_void_p
        self._x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self._x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self._x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self._x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self._x11.XCreateSimpleWindow.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_ulong,
            ctypes.c_ulong,
        ]
        self._x11.XCreateSimpleWindow.restype = ctypes.c_ulong
        self._x11.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        self._x11.XInternAtom.restype = ctypes.c_ulong
        self._x11.XConvertSelection.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
        ]
        self._x11.XGetAtomName.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._x11.XGetAtomName.restype = ctypes.c_void_p
        self._x11.XFree.argtypes = [ctypes.c_void_p]
        self._x11.XPending.argtypes = [ctypes.c_void_p]
        self._x11.XPending.restype = ctypes.c_int
        self._x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._x11.XFlush.argtypes = [ctypes.c_void_p]
        self._x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]

        self._disp = self._x11.XOpenDisplay(None)
        self._win = 0
        if self._disp:
            root = self._x11.XDefaultRootWindow(self._disp)
            self._win = self._x11.XCreateSimpleWindow(self._disp, root, 0, 0, 1, 1, 0, 0, 0)
            self._clip = self._x11.XInternAtom(self._disp, b"CLIPBOARD", 0)
            self._targets = self._x11.XInternAtom(self._disp, b"TARGETS", 0)
            self._prop = self._x11.XInternAtom(self._disp, b"CLIPSTACK_TARGETS", 0)
            self._hint_atom = self._x11.XInternAtom(self._disp, b"x-kde-passwordManagerHint", 0)
            self._hint_prop = self._x11.XInternAtom(self._disp, b"CLIPSTACK_HINT", 0)

    def close(self) -> None:
        if self._disp:
            if self._win:
                self._x11.XDestroyWindow(self._disp, self._win)
                self._win = 0
            self._x11.XCloseDisplay(self._disp)
            self._disp = None

    def _read_selection_prop(
        self, target_atom: int, prop_atom: int
    ) -> tuple[int, int, bytes] | None:
        if not self._disp or not self._win:
            return None
        # Drain stale events
        ev = _XEvent()
        while self._x11.XPending(self._disp):
            self._x11.XNextEvent(self._disp, ctypes.byref(ev))

        self._x11.XConvertSelection(self._disp, self._clip, target_atom, prop_atom, self._win, 0)
        self._x11.XFlush(self._disp)

        deadline = time.monotonic() + 0.08
        notified = False
        while time.monotonic() < deadline:
            if self._x11.XPending(self._disp):
                self._x11.XNextEvent(self._disp, ctypes.byref(ev))
                if ev.type == 31 and ev.xselection.property != 0:  # SelectionNotify
                    notified = True
                    break
                if ev.type == 31 and ev.xselection.property == 0:
                    return None
            else:
                time.sleep(0.005)
        if not notified:
            return None

        actual_type = ctypes.c_ulong()
        actual_fmt = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bytes_after = ctypes.c_ulong()
        data = ctypes.c_void_p()
        self._x11.XGetWindowProperty(
            self._disp,
            self._win,
            prop_atom,
            0,
            4096,
            1,  # delete=True
            0,  # AnyPropertyType
            ctypes.byref(actual_type),
            ctypes.byref(actual_fmt),
            ctypes.byref(nitems),
            ctypes.byref(bytes_after),
            ctypes.byref(data),
        )
        if not data.value:
            return None
        try:
            fmt = int(actual_fmt.value)
            count = int(nitems.value)
            byte_len = count * (ctypes.sizeof(ctypes.c_ulong) if fmt == 32 else max(1, fmt // 8))
            raw = ctypes.string_at(data.value, byte_len)
            return fmt, count, raw
        finally:
            self._x11.XFree(data)

    def inspect_targets(self) -> tuple[list[str], bytes | None]:
        res = self._read_selection_prop(self._targets, self._prop)
        if not res:
            return [], None
        fmt, count, raw = res
        if fmt != 32 or count <= 0:
            return [], None
        atom_arr = (ctypes.c_ulong * count).from_buffer_copy(raw)
        names: list[str] = []
        has_hint = False
        for atom in atom_arr:
            if not atom:
                continue
            name_ptr = self._x11.XGetAtomName(self._disp, atom)
            if name_ptr:
                try:
                    name = ctypes.string_at(name_ptr).decode("utf-8", errors="ignore")
                    names.append(name)
                    if name.lower() == "x-kde-passwordmanagerhint":
                        has_hint = True
                finally:
                    self._x11.XFree(name_ptr)

        hint_payload: bytes | None = None
        if has_hint:
            hint_res = self._read_selection_prop(self._hint_atom, self._hint_prop)
            if hint_res:
                hint_payload = hint_res[2]
        return names, hint_payload


def _query_x11_wm_class(window_id: str) -> str | None:
    if not shutil.which("xprop"):
        return None
    try:
        res = subprocess.run(
            ["xprop", "-id", window_id, "WM_CLASS"],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
        if res.returncode != 0:
            return None
        matches = re.findall(r'"([^"]+)"', res.stdout)
        return matches[-1] if matches else None
    except Exception:
        return None


class X11ClipboardBackend(ClipboardBackend):
    """Clipboard backend for X11 sessions using GdkX11 XFixes notifications + xdotool."""

    backend_name = "x11-xfixes"
    is_wayland = False

    def __init__(self, get_settings: Callable[[], Settings]) -> None:
        self._get_settings = get_settings
        display = Gdk.Display.get_default()
        if display is None:
            raise RuntimeError("No GDK display available for X11 backend")
        self._display = display
        self._clipboard = display.get_clipboard()
        self._handler_id: int | None = None
        self._on_capture: Callable[[ClipboardCapture], None] | None = None
        self._targets_inspector: _X11TargetsInspector | None = None
        try:
            self._targets_inspector = _X11TargetsInspector()
        except Exception as exc:
            logger.debug("X11 targets inspector unavailable: %s", exc)
        self._reader = GdkClipboardReader(
            self._clipboard,
            get_excluded_apps=lambda: self._get_settings().excluded_apps,
            get_capture_images=lambda: self._get_settings().capture_images,
            get_capture_files=lambda: self._get_settings().capture_files,
            get_paused=lambda: self._get_settings().paused,
            get_source_app=self.get_active_app_name,
            max_item_bytes=lambda: self._get_settings().max_item_bytes,
            get_extra_targets=(
                self._targets_inspector.inspect_targets
                if self._targets_inspector is not None
                else None
            ),
        )

    def start(self, on_capture: Callable[[ClipboardCapture], None]) -> None:
        self._on_capture = on_capture
        if self._handler_id is None:
            self._handler_id = self._clipboard.connect("changed", self._on_clipboard_changed)
        logger.info("Started X11 XFixes clipboard monitoring")

    def stop(self) -> None:
        self._reader.cancel()
        if self._handler_id is not None:
            self._clipboard.disconnect(self._handler_id)
            self._handler_id = None
        if self._targets_inspector is not None:
            self._targets_inspector.close()
            self._targets_inspector = None
        self._on_capture = None

    def _on_clipboard_changed(self, clipboard: Gdk.Clipboard) -> None:
        if self._on_capture is None or clipboard.is_local():
            return
        self._reader.schedule_read(self._on_capture)

    def capture_active_window(self) -> str | None:
        if not shutil.which("xdotool"):
            return None
        try:
            res = subprocess.run(
                ["xdotool", "getactivewindow"],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
            wid = res.stdout.strip()
            return wid if res.returncode == 0 and wid else None
        except Exception as exc:
            logger.debug("Failed to capture active X11 window: %s", exc)
            return None

    def get_active_app_name(self) -> str | None:
        wid = self.capture_active_window()
        if not wid:
            return None
        return _query_x11_wm_class(wid)

    def set_clipboard(self, item: ClipboardItem) -> bool:
        return set_gdk_clipboard_item(self._clipboard, item)

    def trigger_paste(
        self,
        target_window: str | None,
        *,
        auto_paste: bool = True,
        target_app_class: str | None = None,
    ) -> PasteResult:
        if not auto_paste:
            return PasteResult(
                clipboard_set=True,
                auto_pasted=False,
                message="Copied to clipboard — press Ctrl+V to paste",
            )

        if not shutil.which("xdotool"):
            return PasteResult(
                clipboard_set=True,
                auto_pasted=False,
                message="Copied (install xdotool for auto-paste) — press Ctrl+V",
            )

        try:
            if target_window:
                subprocess.run(
                    ["xdotool", "windowactivate", "--sync", target_window],
                    capture_output=True,
                    timeout=1.5,
                    check=False,
                )
            time.sleep(0.05)

            wm_class = (target_app_class or "").lower()
            if not wm_class and target_window:
                wm_class = (_query_x11_wm_class(target_window) or "").lower()

            key_combo = "ctrl+shift+v" if wm_class in _TERMINAL_CLASSES else "ctrl+v"
            res = subprocess.run(
                ["xdotool", "key", "--clearmodifiers", key_combo],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            if res.returncode == 0:
                return PasteResult(
                    clipboard_set=True,
                    auto_pasted=True,
                    message="Pasted",
                )
            logger.warning("xdotool paste returned %d: %s", res.returncode, res.stderr.strip())
        except Exception as exc:
            logger.warning("X11 auto-paste failed: %s", exc)

        return PasteResult(
            clipboard_set=True,
            auto_pasted=False,
            message="Copied to clipboard — press Ctrl+V to paste",
        )

    def get_status(self) -> dict[str, object]:
        return {
            "backend": self.backend_name,
            "is_wayland": False,
            "xdotool_available": bool(shutil.which("xdotool")),
        }


def center_x11_window_on_active_monitor(window_xid: int, width: int, height: int) -> bool:
    """Center an X11 window on the monitor containing the pointer or active window."""
    try:
        import ctypes

        libx11 = ctypes.CDLL("libX11.so.6")
        libx11.XOpenDisplay.restype = ctypes.c_void_p
        libx11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        libx11.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
        libx11.XFlush.argtypes = [ctypes.c_void_p]
        libx11.XCloseDisplay.argtypes = [ctypes.c_void_p]

        display = Gdk.Display.get_default()
        if display is None:
            return False

        mon_geom: Gdk.Rectangle | None = None
        seat = display.get_default_seat()
        if seat and seat.get_pointer():
            surface = None
            _, px, py = seat.get_pointer().get_surface_at_position()
            monitors = display.get_monitors()
            # Pick monitor containing active pointer via xdotool getmouselocation if available
            if shutil.which("xdotool"):
                res = subprocess.run(
                    ["xdotool", "getmouselocation", "--shell"],
                    capture_output=True,
                    text=True,
                    timeout=0.5,
                    check=False,
                )
                mx = my = None
                for line in res.stdout.splitlines():
                    if line.startswith("X="):
                        mx = int(line[2:])
                    elif line.startswith("Y="):
                        my = int(line[2:])
                if mx is not None and my is not None:
                    for idx in range(monitors.get_n_items()):
                        m = monitors.get_item(idx)
                        g = m.get_geometry()
                        if g.x <= mx < g.x + g.width and g.y <= my < g.y + g.height:
                            mon_geom = g
                            break
            if mon_geom is None and monitors.get_n_items() > 0:
                mon_geom = monitors.get_item(0).get_geometry()
            del surface, px, py
        if mon_geom is None:
            return False

        target_x = mon_geom.x + max(0, (mon_geom.width - width) // 2)
        target_y = mon_geom.y + max(0, (mon_geom.height - height) // 2)

        xdisp = libx11.XOpenDisplay(None)
        if not xdisp:
            return False
        try:
            libx11.XMoveWindow(xdisp, ctypes.c_ulong(window_xid), target_x, target_y)
            libx11.XFlush(xdisp)
        finally:
            libx11.XCloseDisplay(xdisp)
        return True
    except Exception as exc:
        logger.debug("Failed to center X11 window: %s", exc)
        return False


def schedule_x11_center(widget_window: object, width: int, height: int) -> None:
    """Schedule X11 centering right after the GdkSurface is mapped."""

    def _do_center() -> bool:
        try:
            gi.require_version("GdkX11", "4.0")
            from gi.repository import GdkX11

            surface = widget_window.get_surface()  # type: ignore[attr-defined]
            if isinstance(surface, GdkX11.X11Surface):
                center_x11_window_on_active_monitor(surface.get_xid(), width, height)
        except Exception as exc:
            logger.debug("X11 centering error: %s", exc)
        return False

    GLib.idle_add(_do_center)
