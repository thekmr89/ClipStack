"""Libadwaita Settings window for ClipStack."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from clipstack.config import Settings  # noqa: E402
from clipstack.hotkey import format_shortcut_human  # noqa: E402

_MODIFIER_KEYS = frozenset(
    {
        Gdk.KEY_Shift_L,
        Gdk.KEY_Shift_R,
        Gdk.KEY_Control_L,
        Gdk.KEY_Control_R,
        Gdk.KEY_Alt_L,
        Gdk.KEY_Alt_R,
        Gdk.KEY_Super_L,
        Gdk.KEY_Super_R,
        Gdk.KEY_Meta_L,
        Gdk.KEY_Meta_R,
        Gdk.KEY_Hyper_L,
        Gdk.KEY_Hyper_R,
    }
)


class ShortcutCaptureDialog(Adw.MessageDialog):
    """Modal dialog that listens for a single key combination."""

    def __init__(
        self,
        parent: Gtk.Window,
        current_shortcut: str,
        on_captured: Callable[[str], None],
    ) -> None:
        super().__init__(
            transient_for=parent,
            heading="Press New Shortcut",
            body=(
                f"Current: {format_shortcut_human(current_shortcut)}\n\n"
                "Press a key combination (e.g. Super+V or Ctrl+Alt+V), or Esc to cancel."
            ),
        )
        self._on_captured = on_captured
        self.add_response("cancel", "Cancel")
        self.add_response("reset", "Reset to Super+V")
        self.connect("response", self._on_response)

        ctrl = Gtk.EventControllerKey()
        ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(ctrl)

    def _on_response(self, _dlg: Adw.MessageDialog, response: str) -> None:
        if response == "reset":
            self._on_captured("<Super>v")

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        if keyval in _MODIFIER_KEYS:
            return True

        mods = state & Gtk.accelerator_get_default_mod_mask()
        if not mods:
            return True
        accel = Gtk.accelerator_name(keyval, mods)
        if accel:
            self._on_captured(accel)
            self.close()
        return True


class SettingsWindow(Adw.PreferencesWindow):
    """Preferences window covering shortcut, history limits, capture, theme, and privacy."""

    def __init__(
        self,
        application: Adw.Application,
        *,
        get_settings: Callable[[], Settings],
        on_save: Callable[[Settings], None],
        get_backend_status: Callable[[], dict[str, object]],
    ) -> None:
        super().__init__(application=application, title="ClipStack Settings")
        self.set_default_size(520, 580)
        self._get_settings = get_settings
        self._on_save = on_save
        self._loading = True

        settings = get_settings()

        general_page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        self.add(general_page)

        # Shortcut group
        shortcut_group = Adw.PreferencesGroup(title="Global Shortcut")
        self._shortcut_row = Adw.ActionRow(
            title="Open Clipboard History",
            subtitle=format_shortcut_human(settings.shortcut),
        )
        change_btn = Gtk.Button(label="Change…")
        change_btn.set_valign(Gtk.Align.CENTER)
        change_btn.connect("clicked", self._on_change_shortcut)
        self._shortcut_row.add_suffix(change_btn)
        shortcut_group.add(self._shortcut_row)
        general_page.add(shortcut_group)

        # History & Behavior group
        hist_group = Adw.PreferencesGroup(title="History & Behavior")

        self._max_history_row = Adw.SpinRow.new_with_range(5, 500, 5)
        self._max_history_row.set_title("Maximum history items")
        self._max_history_row.set_subtitle("Pinned items do not count toward this limit")
        self._max_history_row.set_value(settings.max_history)
        self._max_history_row.connect("notify::value", lambda *_: self._save_current())
        hist_group.add(self._max_history_row)

        self._max_mb_row = Adw.SpinRow.new_with_range(1, 50, 1)
        self._max_mb_row.set_title("Maximum item size (MB)")
        self._max_mb_row.set_value(max(1, settings.max_item_bytes // (1024 * 1024)))
        self._max_mb_row.connect("notify::value", lambda *_: self._save_current())
        hist_group.add(self._max_mb_row)

        self._images_row = Adw.SwitchRow(title="Capture images")
        self._images_row.set_active(settings.capture_images)
        self._images_row.connect("notify::active", lambda *_: self._save_current())
        hist_group.add(self._images_row)

        self._files_row = Adw.SwitchRow(title="Capture copied file lists")
        self._files_row.set_active(settings.capture_files)
        self._files_row.connect("notify::active", lambda *_: self._save_current())
        hist_group.add(self._files_row)

        self._autopaste_row = Adw.SwitchRow(
            title="Auto-paste on selection",
            subtitle="Sends Ctrl+V after closing popup (X11, or Wayland with ydotool)",
        )
        self._autopaste_row.set_active(settings.auto_paste)
        self._autopaste_row.connect("notify::active", lambda *_: self._save_current())
        hist_group.add(self._autopaste_row)

        self._autostart_row = Adw.SwitchRow(title="Start automatically on login")
        self._autostart_row.set_active(settings.autostart)
        self._autostart_row.connect("notify::active", lambda *_: self._save_current())
        hist_group.add(self._autostart_row)

        theme_model = Gtk.StringList.new(["Follow System", "Light", "Dark"])
        self._theme_row = Adw.ComboRow(title="Theme", model=theme_model)
        theme_idx = {"system": 0, "light": 1, "dark": 2}.get(settings.theme, 0)
        self._theme_row.set_selected(theme_idx)
        self._theme_row.connect("notify::selected", lambda *_: self._save_current())
        hist_group.add(self._theme_row)

        general_page.add(hist_group)

        # Privacy & Diagnostics page
        privacy_page = Adw.PreferencesPage(
            title="Privacy & Status", icon_name="security-high-symbolic"
        )
        self.add(privacy_page)

        privacy_group = Adw.PreferencesGroup(
            title="Privacy Controls",
            description=(
                "Sensitive password-manager entries (x-kde-passwordManagerHint) are always ignored. "
                "Note: Saved history is stored unencrypted locally at "
                "~/.local/share/clipstack/history.db (permissions 0600)."
            ),
        )

        self._paused_row = Adw.SwitchRow(title="Pause clipboard recording")
        self._paused_row.set_active(settings.paused)
        self._paused_row.connect("notify::active", lambda *_: self._save_current())
        privacy_group.add(self._paused_row)

        self._excluded_row = Adw.EntryRow(title="Excluded apps (comma-separated)")
        self._excluded_row.set_text(", ".join(settings.excluded_apps))
        self._excluded_row.connect("apply", lambda *_: self._save_current())
        self._excluded_row.connect("changed", lambda *_: self._save_current())
        privacy_group.add(self._excluded_row)

        privacy_page.add(privacy_group)

        status = get_backend_status()
        diag_group = Adw.PreferencesGroup(title="Session Diagnostics")
        for key, val in status.items():
            diag_group.add(Adw.ActionRow(title=str(key), subtitle=str(val)))
        privacy_page.add(diag_group)

        self._loading = False

    def _on_change_shortcut(self, _btn: Gtk.Button) -> None:
        current = self._get_settings().shortcut

        def _captured(accel: str) -> None:
            self._shortcut_row.set_subtitle(format_shortcut_human(accel))
            self._save_current(shortcut_override=accel)

        dlg = ShortcutCaptureDialog(self, current, _captured)
        dlg.present()

    def _save_current(self, shortcut_override: str | None = None) -> None:
        if self._loading:
            return
        cur = self._get_settings()
        theme_map = {0: "system", 1: "light", 2: "dark"}
        excluded = [
            part.strip().lower()
            for part in self._excluded_row.get_text().split(",")
            if part.strip()
        ]
        updated = Settings(
            shortcut=shortcut_override or cur.shortcut,
            max_history=int(self._max_history_row.get_value()),
            max_item_bytes=int(self._max_mb_row.get_value()) * 1024 * 1024,
            capture_images=self._images_row.get_active(),
            capture_files=self._files_row.get_active(),
            autostart=self._autostart_row.get_active(),
            paused=self._paused_row.get_active(),
            theme=theme_map.get(self._theme_row.get_selected(), "system"),
            auto_paste=self._autopaste_row.get_active(),
            excluded_apps=excluded,
            previous_message_tray_binding=cur.previous_message_tray_binding,
        )
        self._on_save(updated)
