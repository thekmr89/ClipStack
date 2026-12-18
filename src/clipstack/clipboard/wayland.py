"""Wayland clipboard backend using GNOME Shell D-Bus bridge + Gdk.Clipboard/ydotool."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Callable

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gdk, Gio, GLib  # noqa: E402

from clipstack.clipboard.base import ClipboardBackend, ClipboardCapture, PasteResult  # noqa: E402
from clipstack.clipboard.gdk_helpers import (  # noqa: E402
    FILE_MIME_CANDIDATES,
    IMAGE_MIME_CANDIDATES,
    TEXT_MIME_CANDIDATES,
    GdkClipboardReader,
    parse_uri_list,
    set_gdk_clipboard_item,
)
from clipstack.config import Settings  # noqa: E402
from clipstack.privacy import is_excluded_app, is_sensitive_mime_list  # noqa: E402
from clipstack.storage import ClipboardItem  # noqa: E402

logger = logging.getLogger(__name__)

BRIDGE_BUS_NAME = "org.clipstack.ShellBridge"
BRIDGE_OBJECT_PATH = "/org/clipstack/ShellBridge"
BRIDGE_INTERFACE = "org.clipstack.ShellBridge"


def _has_ydotool_socket() -> bool:
    if not shutil.which("ydotool"):
        return False
    sock = os.environ.get("YDOTOOL_SOCKET", "/tmp/.ydotool_socket")
    if os.path.exists(sock) and os.access(sock, os.R_OK | os.W_OK):
        return True
    # Ubuntu ydotool 0.1.8 works directly via /dev/uinput if user has uinput permissions
    return os.path.exists("/dev/uinput") and os.access("/dev/uinput", os.W_OK)


class WaylandClipboardBackend(ClipboardBackend):
    """Clipboard backend for GNOME Wayland sessions.

    Primary monitoring: connects via session D-Bus to the ClipStack GNOME Shell
    extension (`org.clipstack.ShellBridge`), which listens to `Meta.Selection`
    inside Mutter so copies from unfocused Wayland and XWayland apps are captured
    without polling.

    Fallback monitoring: attaches to `Gdk.Clipboard` `"changed"` (captures updates
    when ClipStack or bridged selections trigger GDK updates).
    """

    backend_name = "wayland-gnome-bridge"
    is_wayland = True

    def __init__(self, get_settings: Callable[[], Settings]) -> None:
        self._get_settings = get_settings
        display = Gdk.Display.get_default()
        if display is None:
            raise RuntimeError("No GDK display available for Wayland backend")
        self._clipboard = display.get_clipboard()
        self._on_capture: Callable[[ClipboardCapture], None] | None = None
        self._gdk_handler_id: int | None = None
        self._dbus_proxy: Gio.DBusProxy | None = None
        self._dbus_sub_id: int | None = None
        self._bridge_active = False
        self._last_digest: str | None = None
        self._ignore_until = 0.0
        self._reader = GdkClipboardReader(
            self._clipboard,
            get_excluded_apps=lambda: self._get_settings().excluded_apps,
            get_capture_images=lambda: self._get_settings().capture_images,
            get_capture_files=lambda: self._get_settings().capture_files,
            get_paused=lambda: self._get_settings().paused,
            get_source_app=self.get_active_app_name,
            max_item_bytes=lambda: self._get_settings().max_item_bytes,
        )

    def start(self, on_capture: Callable[[ClipboardCapture], None]) -> None:
        self._on_capture = on_capture
        if self._gdk_handler_id is None:
            self._gdk_handler_id = self._clipboard.connect("changed", self._on_gdk_changed)
        self._connect_shell_bridge()

    def stop(self) -> None:
        self._reader.cancel()
        if self._gdk_handler_id is not None:
            self._clipboard.disconnect(self._gdk_handler_id)
            self._gdk_handler_id = None
        if self._dbus_sub_id is not None and self._dbus_proxy is not None:
            self._dbus_proxy.disconnect(self._dbus_sub_id)
            self._dbus_sub_id = None
        self._dbus_proxy = None
        self._bridge_active = False
        self._on_capture = None

    def _connect_shell_bridge(self) -> None:
        try:
            proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.DO_NOT_AUTO_START,
                None,
                BRIDGE_BUS_NAME,
                BRIDGE_OBJECT_PATH,
                BRIDGE_INTERFACE,
                None,
            )
            self._dbus_proxy = proxy
            proxy.connect("notify::g-name-owner", self._on_bridge_owner_changed)
            self._dbus_sub_id = proxy.connect("g-signal", self._on_bridge_signal)
            self._bridge_active = bool(proxy.get_name_owner())
            if self._bridge_active:
                logger.info("Connected to GNOME Shell clipboard bridge (%s)", BRIDGE_BUS_NAME)
            else:
                logger.warning(
                    "GNOME Shell clipboard bridge not active; falling back to GDK clipboard signals"
                )
        except Exception as exc:
            logger.warning("Failed to attach Wayland GNOME Shell bridge: %s", exc)
            self._bridge_active = False

    def _on_bridge_owner_changed(self, proxy: Gio.DBusProxy, _pspec: object) -> None:
        self._bridge_active = bool(proxy.get_name_owner())
        logger.info("GNOME Shell clipboard bridge active=%s", self._bridge_active)

    def _on_gdk_changed(self, clipboard: Gdk.Clipboard) -> None:
        if self._on_capture is None or self._bridge_active or clipboard.is_local():
            return
        self._reader.schedule_read(self._on_capture)

    def _on_bridge_signal(
        self,
        proxy: Gio.DBusProxy,
        _sender: str | None,
        signal_name: str,
        parameters: GLib.Variant,
    ) -> None:
        if signal_name != "ClipboardChanged" or self._on_capture is None:
            return
        if time.monotonic() < self._ignore_until:
            return

        settings = self._get_settings()
        if settings.paused:
            return

        try:
            _seq, source_app, mime_types = parameters.unpack()
        except Exception as exc:
            logger.debug("Invalid bridge signal payload: %s", exc)
            return

        source = source_app or None
        if is_excluded_app(source, settings.excluded_apps):
            logger.debug("Ignored Wayland clipboard event from excluded app")
            return

        lower_map = {m.lower(): m for m in mime_types}
        if "x-kde-passwordmanagerhint" in lower_map:
            hint_bytes = self._fetch_mime_bytes(lower_map["x-kde-passwordmanagerhint"], 128)
            if is_sensitive_mime_list(mime_types, hint_bytes):
                return
        elif is_sensitive_mime_list(mime_types):
            return

        self._read_via_bridge(proxy, list(mime_types), source, settings)

    def _fetch_mime_bytes(self, mime_type: str, max_bytes: int) -> bytes | None:
        if self._dbus_proxy is None:
            return None
        try:
            res = self._dbus_proxy.call_sync(
                "GetClipboardContent",
                GLib.Variant("(s)", (mime_type,)),
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
            data = res.unpack()[0]
            raw = bytes(data)
            if len(raw) > max_bytes:
                logger.info("Skipped oversized Wayland clipboard payload (%d bytes)", len(raw))
                return None
            return raw
        except Exception as exc:
            logger.debug("Bridge GetClipboardContent(%s) failed: %s", mime_type, exc)
            return None

    def _emit_if_new(self, prefix: str, payload: bytes, capture: ClipboardCapture) -> None:
        digest = hashlib.sha256(prefix.encode() + payload).hexdigest()
        if digest == self._last_digest:
            return
        self._last_digest = digest
        if self._on_capture is not None:
            self._on_capture(capture)

    def _read_via_bridge(
        self,
        _proxy: Gio.DBusProxy,
        mime_types: list[str],
        source_app: str | None,
        settings: Settings,
    ) -> None:
        mime_set = set(mime_types)

        if settings.capture_files:
            for fm in FILE_MIME_CANDIDATES:
                if fm in mime_set:
                    raw = self._fetch_mime_bytes(fm, settings.max_item_bytes)
                    if raw:
                        paths = parse_uri_list(
                            raw.decode("utf-8", errors="replace"),
                            gnome_copied=(fm == "x-special/gnome-copied-files"),
                        )
                        if paths:
                            self._emit_if_new(
                                "files:",
                                "\n".join(paths).encode("utf-8"),
                                ClipboardCapture(
                                    kind="files",
                                    mime_type="text/uri-list",
                                    file_paths=paths,
                                    source_app=source_app,
                                ),
                            )
                            return

        has_text = any(tm in mime_set for tm in TEXT_MIME_CANDIDATES)
        image_mime = next((im for im in IMAGE_MIME_CANDIDATES if im in mime_set), None)

        if settings.capture_images and image_mime and not has_text:
            raw = self._fetch_mime_bytes(image_mime, settings.max_item_bytes)
            if raw:
                self._capture_image_bytes(raw, image_mime, source_app)
                return

        for tm in TEXT_MIME_CANDIDATES:
            if tm in mime_set:
                raw = self._fetch_mime_bytes(tm, settings.max_item_bytes)
                if raw:
                    text = raw.decode("utf-8", errors="replace")
                    if text:
                        self._emit_if_new(
                            "text:",
                            raw,
                            ClipboardCapture(
                                kind="text",
                                mime_type="text/plain;charset=utf-8",
                                text=text,
                                source_app=source_app,
                            ),
                        )
                        return

        if settings.capture_images and image_mime:
            raw = self._fetch_mime_bytes(image_mime, settings.max_item_bytes)
            if raw:
                self._capture_image_bytes(raw, image_mime, source_app)

    def _capture_image_bytes(self, raw: bytes, image_mime: str, source_app: str | None) -> None:
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(raw))
            png_bytes = bytes(texture.save_to_png_bytes().get_data() or b"")
            if not png_bytes:
                return
            self._emit_if_new(
                "image:",
                png_bytes,
                ClipboardCapture(
                    kind="image",
                    mime_type="image/png",
                    png_bytes=png_bytes,
                    width=texture.get_width(),
                    height=texture.get_height(),
                    source_app=source_app,
                ),
            )
        except Exception as exc:
            logger.debug("Failed to decode Wayland image (%s): %s", image_mime, exc)

    def capture_active_window(self) -> str | None:
        return self.get_active_app_name()

    def get_active_app_name(self) -> str | None:
        if self._dbus_proxy is None or not self._bridge_active:
            return None
        try:
            res = self._dbus_proxy.call_sync(
                "GetFocusedApp", None, Gio.DBusCallFlags.NONE, 500, None
            )
            val = res.unpack()[0]
            return str(val) if val else None
        except Exception:
            return None

    def set_clipboard(self, item: ClipboardItem) -> bool:
        self._ignore_until = time.monotonic() + 0.5
        ok = set_gdk_clipboard_item(self._clipboard, item)
        if ok:
            return True
        # Fallback to wl-copy if installed
        if shutil.which("wl-copy"):
            try:
                if item.kind == "text" and item.text_content is not None:
                    subprocess.Popen(
                        ["wl-copy", "--type", "text/plain;charset=utf-8"],
                        stdin=subprocess.PIPE,
                    ).communicate(item.text_content.encode("utf-8"), timeout=1.0)
                    return True
                if item.kind == "image" and item.blob_content:
                    subprocess.Popen(
                        ["wl-copy", "--type", "image/png"],
                        stdin=subprocess.PIPE,
                    ).communicate(item.blob_content, timeout=1.0)
                    return True
            except Exception as exc:
                logger.warning("wl-copy fallback failed: %s", exc)
        return False

    def trigger_paste(
        self,
        target_window: str | None,
        *,
        auto_paste: bool = True,
        target_app_class: str | None = None,
    ) -> PasteResult:
        del target_window, target_app_class
        if auto_paste and _has_ydotool_socket():
            try:
                time.sleep(0.06)
                # Keycodes: 29 = LeftCtrl, 47 = V
                res = subprocess.run(
                    ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"],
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
                logger.warning("ydotool paste failed: %s", res.stderr.strip())
            except Exception as exc:
                logger.warning("ydotool error: %s", exc)

        return PasteResult(
            clipboard_set=True,
            auto_pasted=False,
            message="Copied to clipboard — press Ctrl+V to paste",
        )

    def get_status(self) -> dict[str, object]:
        return {
            "backend": self.backend_name,
            "is_wayland": True,
            "bridge_active": self._bridge_active,
            "ydotool_ready": _has_ydotool_socket(),
            "wl_copy_available": bool(shutil.which("wl-copy")),
        }
