"""Libadwaita Settings window for ClipStack."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from clipstack.config import DEFAULT_SHORTCUT, Settings  # noqa: E402
from clipstack.hotkey import (  # noqa: E402
    ShortcutConflict,
    find_gnome_shortcut_conflicts,
    format_shortcut_human,
    validate_and_normalize_shortcut,
)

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


def _format_conflict_summary(conflicts: list[ShortcutConflict]) -> str:
    names = ", ".join(c.description for c in conflicts[:2])
    if len(conflicts) > 2:
        names += f" (+{len(conflicts) - 2} more)"
    return names


class ShortcutCaptureDialog(Adw.MessageDialog):
    """Modal key-capture widget that validates and checks GNOME shortcut conflicts."""

    def __init__(
        self,
        parent: Gtk.Window,
        current_shortcut: str,
        on_captured: Callable[[str, list[ShortcutConflict]], None],
    ) -> None:
        super().__init__(
            transient_for=parent,
            heading="Press New Shortcut",
            body=(
                f"Current: {format_shortcut_human(current_shortcut)}\n"
                "Press a key combination (e.g. Ctrl+Alt+V or Alt+V), or Esc to cancel."
            ),
        )
        self._on_captured = on_captured
        self._pending_accel: str | None = None
        self._pending_conflicts: list[ShortcutConflict] = []

        self.add_response("cancel", "Cancel")
        self.add_response("reset", "Reset to default (Alt+V)")
        self.add_response("apply", "Apply Anyway")
        self.set_response_enabled("apply", False)
        self.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
        self.connect("response", self._on_response)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(6)

        self._preview_label = Gtk.ShortcutLabel(accelerator=current_shortcut)
        self._preview_label.set_halign(Gtk.Align.CENTER)
        box.append(self._preview_label)

        self._feedback_label = Gtk.Label(
            label="Waiting for key combination…",
            xalign=0.5,
            wrap=True,
        )
        self._feedback_label.add_css_class("dim-label")
        box.append(self._feedback_label)
        self.set_extra_child(box)

        ctrl = Gtk.EventControllerKey()
        ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(ctrl)

    def _on_response(self, _dlg: Adw.MessageDialog, response: str) -> None:
        if response == "reset":
            conflicts = find_gnome_shortcut_conflicts(DEFAULT_SHORTCUT)
            self._on_captured(DEFAULT_SHORTCUT, conflicts)
        elif response == "apply" and self._pending_accel is not None:
            self._on_captured(self._pending_accel, self._pending_conflicts)

    def _set_feedback(self, message: str, *, is_warning: bool = False) -> None:
        self._feedback_label.set_text(message)
        if is_warning:
            self._feedback_label.remove_css_class("dim-label")
            self._feedback_label.add_css_class("warning")
        else:
            self._feedback_label.remove_css_class("warning")
            self._feedback_label.add_css_class("dim-label")

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        mods = state & Gtk.accelerator_get_default_mod_mask()
        if keyval == Gdk.KEY_Escape and not mods:
            self.close()
            return True
        if keyval in _MODIFIER_KEYS:
            return True

        raw_accel = Gtk.accelerator_name(keyval, mods)
        try:
            normalized = validate_and_normalize_shortcut(raw_accel)
        except ValueError as exc:
            self._pending_accel = None
            self._pending_conflicts = []
            self.set_response_enabled("apply", False)
            self._set_feedback(str(exc), is_warning=True)
            return True

        conflicts = find_gnome_shortcut_conflicts(normalized)
        self._preview_label.set_accelerator(normalized)
        if conflicts:
            self._pending_accel = normalized
            self._pending_conflicts = conflicts
            self.set_response_enabled("apply", True)
            self._set_feedback(
                f"Warning: {format_shortcut_human(normalized)} conflicts with "
                f"{_format_conflict_summary(conflicts)}. Press another combo or click Apply Anyway.",
                is_warning=True,
            )
            return True

        self._on_captured(normalized, [])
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
        self.set_default_size(600, 620)
        self._get_settings = get_settings
        self._on_save = on_save
        self._loading = True

        settings = get_settings()

        general_page = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        self.add(general_page)

        # Shortcut group
        shortcut_group = Adw.PreferencesGroup(
            title="Shortcut",
            description=(
                "Note: Alt+V is used as a menu shortcut by some apps (e.g. the View menu), "
                "so you can switch to another shortcut if it conflicts."
            ),
        )
        self._shortcut_row = Adw.ActionRow(
            title="Shortcut",
            subtitle=format_shortcut_human(settings.shortcut),
        )
        shortcut_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        shortcut_actions.set_valign(Gtk.Align.CENTER)

        self._shortcut_label = Gtk.ShortcutLabel(accelerator=settings.shortcut)
        self._shortcut_label.set_valign(Gtk.Align.CENTER)
        shortcut_actions.append(self._shortcut_label)

        change_btn = Gtk.Button(label="Change…")
        change_btn.set_valign(Gtk.Align.CENTER)
        change_btn.connect("clicked", self._on_change_shortcut)
        shortcut_actions.append(change_btn)

        self._reset_shortcut_btn = Gtk.Button(label="Reset to default (Alt+V)")
        self._reset_shortcut_btn.set_valign(Gtk.Align.CENTER)
        self._reset_shortcut_btn.set_sensitive(settings.shortcut != DEFAULT_SHORTCUT)
        self._reset_shortcut_btn.connect("clicked", self._on_reset_shortcut)
        shortcut_actions.append(self._reset_shortcut_btn)

        self._shortcut_row.add_suffix(shortcut_actions)
        shortcut_group.add(self._shortcut_row)

        self._conflict_row = Adw.ActionRow(title="GNOME Shortcut Conflict")
        self._conflict_row.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._conflict_row.add_css_class("warning")
        self._conflict_row.set_visible(False)
        shortcut_group.add(self._conflict_row)

        general_page.add(shortcut_group)

        # History & Behavior group
        hist_group = Adw.PreferencesGroup(title="History &amp; Behavior")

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
        self._refresh_conflict_warning(
            settings.shortcut,
            find_gnome_shortcut_conflicts(settings.shortcut),
        )

    def _refresh_conflict_warning(self, accel: str, conflicts: list[ShortcutConflict]) -> None:
        if conflicts:
            self._conflict_row.set_subtitle(
                f"{format_shortcut_human(accel)} conflicts with {_format_conflict_summary(conflicts)}"
            )
            self._conflict_row.set_visible(True)
        else:
            self._conflict_row.set_visible(False)

    def sync_shortcut_display(self, accel: str) -> None:
        """Refresh displayed shortcut and conflict warning when updated externally."""
        self._shortcut_row.set_subtitle(format_shortcut_human(accel))
        self._shortcut_label.set_accelerator(accel)
        self._reset_shortcut_btn.set_sensitive(accel != DEFAULT_SHORTCUT)
        self._refresh_conflict_warning(accel, find_gnome_shortcut_conflicts(accel))

    def _apply_shortcut_ui(self, accel: str, conflicts: list[ShortcutConflict]) -> None:
        self._shortcut_row.set_subtitle(format_shortcut_human(accel))
        self._shortcut_label.set_accelerator(accel)
        self._reset_shortcut_btn.set_sensitive(accel != DEFAULT_SHORTCUT)
        self._refresh_conflict_warning(accel, conflicts)
        self._save_current(shortcut_override=accel)
        msg = f"Shortcut updated to {format_shortcut_human(accel)}"
        if conflicts:
            msg += " (conflicts with GNOME shortcut)"
        self.add_toast(Adw.Toast.new(msg))

    def _on_change_shortcut(self, _btn: Gtk.Button) -> None:
        current = self._get_settings().shortcut
        dlg = ShortcutCaptureDialog(self, current, self._apply_shortcut_ui)
        dlg.present()

    def _on_reset_shortcut(self, _btn: Gtk.Button) -> None:
        conflicts = find_gnome_shortcut_conflicts(DEFAULT_SHORTCUT)
        self._apply_shortcut_ui(DEFAULT_SHORTCUT, conflicts)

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
