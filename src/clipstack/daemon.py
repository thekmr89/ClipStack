"""Single-instance Gio.Application daemon and UI coordinator for ClipStack."""

from __future__ import annotations

import logging
import signal

import gi

gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib  # noqa: E402

from clipstack import APP_ID, DISPLAY_NAME  # noqa: E402
from clipstack.clipboard import (  # noqa: E402
    ClipboardBackend,
    ClipboardCapture,
    create_clipboard_backend,
)
from clipstack.config import Settings, get_config_path, load_settings, save_settings  # noqa: E402
from clipstack.hotkey import (  # noqa: E402
    apply_gnome_hotkey,
    repair_autostart_if_needed,
    repair_gnome_hotkey_if_needed,
    sync_autostart,
)
from clipstack.storage import ClipboardItem, ClipboardStore  # noqa: E402
from clipstack.ui import ClipboardPopupWindow, SettingsWindow, apply_theme_preference  # noqa: E402

logger = logging.getLogger(__name__)


class ClipStackApplication(Adw.Application):
    """Background daemon + popup UI managed as a single-instance Gio.Application."""

    def __init__(self, *, headless_daemon: bool = False) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self._headless_daemon = headless_daemon
        self._settings: Settings = load_settings()
        self._store: ClipboardStore | None = None
        self._backend: ClipboardBackend | None = None
        self._popup: ClipboardPopupWindow | None = None
        self._settings_win: SettingsWindow | None = None
        self._held = False
        self._pending_target_window: str | None = None
        self._pending_target_app: str | None = None

        self.add_main_option(
            "toggle",
            ord("t"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Toggle clipboard history popup",
            None,
        )
        self.add_main_option(
            "show",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Show clipboard history popup",
            None,
        )
        self.add_main_option(
            "hide",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Hide clipboard history popup",
            None,
        )
        self.add_main_option(
            "daemon",
            ord("d"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Run background clipboard monitor daemon",
            None,
        )
        self.add_main_option(
            "settings",
            ord("s"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Open settings window",
            None,
        )
        self.add_main_option(
            "quit",
            ord("q"),
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Quit running ClipStack daemon",
            None,
        )
        self.add_main_option(
            "reload-settings",
            0,
            GLib.OptionFlags.NONE,
            GLib.OptionArg.NONE,
            "Reload settings from disk",
            None,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        if not self._held:
            self.hold()
            self._held = True

        self._settings = load_settings()
        apply_theme_preference(self._settings.theme)
        self._store = ClipboardStore()
        self._backend = create_clipboard_backend(lambda: self._settings)
        self._backend.start(self._on_clipboard_capture)

        # Ensure GNOME custom keybinding is registered on first run, and repair stale entries on upgrade
        if not get_config_path().exists():
            apply_gnome_hotkey(self._settings, persist_settings=True)
            sync_autostart(self._settings.autostart)
        else:
            repair_gnome_hotkey_if_needed(self._settings)
            repair_autostart_if_needed(self._settings.autostart)

        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_unix_signal)

        logger.info(
            "ClipStack daemon started (backend=%s, db=%s)",
            self._backend.backend_name,
            self._store.db_path,
        )

    def do_shutdown(self) -> None:
        if self._backend is not None:
            self._backend.stop()
            self._backend = None
        if self._store is not None:
            self._store.close()
            self._store = None
        Adw.Application.do_shutdown(self)

    def _on_unix_signal(self) -> bool:
        logger.info("Received termination signal, shutting down")
        self.quit()
        return False

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        opts = command_line.get_options_dict()

        if opts.contains("quit"):
            self.quit()
            return 0
        if opts.contains("reload-settings"):
            self._reload_settings()
            return 0
        if opts.contains("settings"):
            self._open_settings()
            return 0
        if opts.contains("show"):
            self._show_popup()
            return 0
        if opts.contains("hide"):
            self._hide_popup()
            return 0
        if opts.contains("toggle"):
            self._toggle_popup()
            return 0
        if opts.contains("daemon"):
            return 0

        # Default action when launched directly (e.g. from app grid): toggle popup
        if not self._headless_daemon:
            self._toggle_popup()
        return 0

    def _ensure_popup(self) -> ClipboardPopupWindow:
        if self._popup is None:
            assert self._store is not None and self._backend is not None
            self._popup = ClipboardPopupWindow(
                self,
                store=self._store,
                is_wayland=self._backend.is_wayland,
                get_paused=lambda: self._settings.paused,
                on_toggle_pause=self._toggle_pause,
                on_select_item=self._on_select_item,
                on_open_settings=self._open_settings,
                get_status_hint=self._get_status_hint,
            )
        return self._popup

    def _get_status_hint(self) -> str | None:
        if self._backend is None:
            return None
        status = self._backend.get_status()
        if status.get("is_wayland") and not status.get("bridge_active"):
            return (
                "Wayland background capture needs the ClipStack GNOME extension enabled "
                "(re-login once after install)."
            )
        return None

    def _toggle_popup(self) -> None:
        popup = self._ensure_popup()
        if popup.is_visible():
            self._hide_popup()
        else:
            self._show_popup()

    def _show_popup(self) -> None:
        if self._backend is not None:
            self._pending_target_window = self._backend.capture_active_window()
            self._pending_target_app = self._backend.get_active_app_name()
        popup = self._ensure_popup()
        popup.open_popup()

    def _hide_popup(self) -> None:
        if self._popup is not None and self._popup.is_visible():
            self._popup.close_popup()

    def _reload_settings(self) -> None:
        self._settings = load_settings()
        apply_theme_preference(self._settings.theme)
        if self._settings_win is not None and self._settings_win.is_visible():
            self._settings_win.sync_shortcut_display(self._settings.shortcut)

    def _toggle_pause(self) -> bool:
        self._settings = load_settings()
        self._settings.paused = not self._settings.paused
        self._settings = save_settings(self._settings)
        return self._settings.paused

    def _on_clipboard_capture(self, capture: ClipboardCapture) -> None:
        if self._store is None or self._settings.paused:
            return
        item: ClipboardItem | None = None
        if capture.kind == "text" and capture.text is not None:
            item = self._store.add_text(
                capture.text,
                mime_type=capture.mime_type,
                source_app=capture.source_app,
                max_history=self._settings.max_history,
                max_item_bytes=self._settings.max_item_bytes,
            )
        elif capture.kind == "image" and capture.png_bytes is not None:
            item = self._store.add_image(
                capture.png_bytes,
                width=capture.width,
                height=capture.height,
                mime_type=capture.mime_type,
                source_app=capture.source_app,
                max_history=self._settings.max_history,
                max_item_bytes=self._settings.max_item_bytes,
            )
        elif capture.kind == "files" and capture.file_paths:
            item = self._store.add_files(
                capture.file_paths,
                mime_type=capture.mime_type,
                source_app=capture.source_app,
                max_history=self._settings.max_history,
                max_item_bytes=self._settings.max_item_bytes,
            )

        if item is not None:
            logger.debug(
                "Captured clipboard %s item id=%d (%d bytes)", item.kind, item.id, item.byte_size
            )
            if self._popup is not None and self._popup.is_visible():
                self._popup.refresh_list()

    def _on_select_item(self, item: ClipboardItem) -> None:
        if self._backend is None:
            return
        target_win = self._pending_target_window
        target_app = self._pending_target_app
        copied = self._backend.set_clipboard(item)
        if self._popup is not None:
            self._popup.close_popup()

        if not copied:
            self._notify("Failed to copy item to clipboard")
            return

        auto_paste = self._settings.auto_paste

        def _finish_paste() -> bool:
            assert self._backend is not None
            res = self._backend.trigger_paste(
                target_win,
                auto_paste=auto_paste,
                target_app_class=target_app,
            )
            if not res.auto_pasted:
                self._notify(res.message)
            return False

        GLib.timeout_add(65, _finish_paste)

    def _notify(self, message: str) -> None:
        notif = Gio.Notification.new(DISPLAY_NAME)
        notif.set_body(message)
        self.send_notification("paste-hint", notif)

    def _open_settings(self) -> None:
        self._settings = load_settings()
        if self._settings_win is not None and self._settings_win.is_visible():
            self._settings_win.sync_shortcut_display(self._settings.shortcut)
            self._settings_win.present()
            return
        self._settings_win = SettingsWindow(
            self,
            get_settings=lambda: self._settings,
            on_save=self._on_settings_saved,
            get_backend_status=lambda: self._backend.get_status() if self._backend else {},
        )
        self._settings_win.connect("close-request", self._on_settings_closed)
        self._settings_win.present()

    def _on_settings_closed(self, _win: SettingsWindow) -> bool:
        self._settings_win = None
        return False

    def _on_settings_saved(self, new_settings: Settings) -> None:
        old = self._settings
        self._settings = save_settings(new_settings)
        apply_theme_preference(self._settings.theme)

        if self._store is not None and self._settings.max_history < old.max_history:
            self._store.prune_to_limit(self._settings.max_history)

        if self._settings.shortcut != old.shortcut:
            apply_gnome_hotkey(self._settings, persist_settings=True)

        if self._settings.autostart != old.autostart:
            sync_autostart(self._settings.autostart)
