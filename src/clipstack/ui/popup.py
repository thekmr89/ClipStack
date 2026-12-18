"""Compact Win+V style clipboard history popup window."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from clipstack.clipboard.x11 import schedule_x11_center  # noqa: E402
from clipstack.storage import ClipboardItem, ClipboardStore  # noqa: E402
from clipstack.ui.row import ClipboardRow  # noqa: E402
from clipstack.ui.styles import ensure_css_loaded  # noqa: E402

logger = logging.getLogger(__name__)

POPUP_WIDTH = 400
POPUP_HEIGHT = 500


class ClipboardPopupWindow(Gtk.Window):
    """Centered, undecorated, keyboard-first clipboard history popup."""

    def __init__(
        self,
        application: Adw.Application,
        *,
        store: ClipboardStore,
        is_wayland: bool,
        get_paused: Callable[[], bool],
        on_toggle_pause: Callable[[], bool],
        on_select_item: Callable[[ClipboardItem], None],
        on_open_settings: Callable[[], None],
        get_status_hint: Callable[[], str | None],
    ) -> None:
        super().__init__(application=application, title="ClipStack")
        self._store = store
        self._is_wayland = is_wayland
        self._get_paused = get_paused
        self._on_toggle_pause = on_toggle_pause
        self._on_select_item = on_select_item
        self._on_open_settings = on_open_settings
        self._get_status_hint = get_status_hint

        self._shown_at = 0.0
        self._suppress_auto_close = False

        ensure_css_loaded()
        self.set_default_size(POPUP_WIDTH, POPUP_HEIGHT)
        self.set_size_request(POPUP_WIDTH, POPUP_HEIGHT)
        self.set_resizable(False)
        self.set_decorated(False)
        self.set_deletable(False)
        self.add_css_class("clipstack-popup")

        self._toast_overlay = Adw.ToastOverlay()
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._toast_overlay.set_child(root)
        self.set_child(self._toast_overlay)

        root.append(self._build_header())

        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search clipboard history…")
        self._search_entry.add_css_class("clipstack-search")
        self._search_entry.connect("search-changed", lambda _e: self.refresh_list())
        self._search_entry.connect("activate", lambda _e: self._activate_selected())
        root.append(self._search_entry)

        self._banner_label = Gtk.Label(xalign=0.0, wrap=True)
        self._banner_label.add_css_class("clip-banner")
        self._banner_label.set_visible(False)
        root.append(self._banner_label)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._list_box = Gtk.ListBox()
        self._list_box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._list_box.set_activate_on_single_click(True)
        self._list_box.add_css_class("clipstack-list")
        self._list_box.connect("row-activated", self._on_row_activated)

        self._empty_label = Gtk.Label(label="Clipboard history is empty")
        self._empty_label.add_css_class("dim-label")
        self._empty_label.set_margin_top(48)
        self._list_box.set_placeholder(self._empty_label)

        scrolled.set_child(self._list_box)
        root.append(scrolled)

        footer = Gtk.Label(
            label="Enter: Paste  •  Ctrl+P: Pin  •  Del: Remove  •  Esc: Close",
            xalign=0.5,
        )
        footer.add_css_class("clip-footer")
        root.append(footer)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        self.connect("notify::is-active", self._on_is_active_changed)
        self.connect("close-request", self._on_close_request)

    def _build_header(self) -> Gtk.Box:
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.add_css_class("clipstack-header")

        icon = Gtk.Image.new_from_icon_name("edit-paste-symbolic")
        header.append(icon)

        title = Gtk.Label(label="Clipboard", xalign=0.0)
        title.add_css_class("clipstack-title")
        title.set_hexpand(True)
        header.append(title)

        self._pause_btn = Gtk.ToggleButton()
        self._pause_btn.set_icon_name("media-playback-pause-symbolic")
        self._pause_btn.add_css_class("flat")
        self._pause_btn.set_tooltip_text("Pause clipboard recording")
        self._pause_btn.set_active(self._get_paused())
        self._pause_handler = self._pause_btn.connect("toggled", self._handle_pause_toggled)
        header.append(self._pause_btn)

        clear_btn = Gtk.Button(label="Clear all")
        clear_btn.add_css_class("flat")
        clear_btn.set_tooltip_text("Clear unpinned clipboard history")
        clear_btn.connect("clicked", lambda _b: self._confirm_clear_all())
        header.append(clear_btn)

        settings_btn = Gtk.Button.new_from_icon_name("emblem-system-symbolic")
        settings_btn.add_css_class("flat")
        settings_btn.set_tooltip_text("Settings")
        settings_btn.connect("clicked", lambda _b: self._open_settings_clicked())
        header.append(settings_btn)
        return header

    def _handle_pause_toggled(self, btn: Gtk.ToggleButton) -> None:
        new_paused = self._on_toggle_pause()
        btn.handler_block(self._pause_handler)
        btn.set_active(new_paused)
        btn.handler_unblock(self._pause_handler)
        self.show_toast("Recording paused" if new_paused else "Recording resumed")

    def _open_settings_clicked(self) -> None:
        self._suppress_auto_close = True
        self.hide()
        self._on_open_settings()
        self._suppress_auto_close = False

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(2)
        self._toast_overlay.add_toast(toast)

    def open_popup(self) -> None:
        """Reset search, refresh items, present centered, and focus search box."""
        self._shown_at = time.monotonic()
        self._suppress_auto_close = False

        paused = self._get_paused()
        self._pause_btn.handler_block(self._pause_handler)
        self._pause_btn.set_active(paused)
        self._pause_btn.handler_unblock(self._pause_handler)

        hint = self._get_status_hint()
        if hint:
            self._banner_label.set_text(hint)
            self._banner_label.set_visible(True)
        else:
            self._banner_label.set_visible(False)

        self._search_entry.set_text("")
        self.refresh_list()
        self.present()
        if not self._is_wayland:
            schedule_x11_center(self, POPUP_WIDTH, POPUP_HEIGHT)
        GLib.idle_add(self._focus_search_entry)

    def _focus_search_entry(self) -> bool:
        self._search_entry.grab_focus()
        return False

    def close_popup(self) -> None:
        self.hide()

    def refresh_list(self) -> None:
        """Reload rows from SQLite matching the current search query."""
        selected_id = self._selected_item_id()
        while (child := self._list_box.get_first_child()) is not None:
            self._list_box.remove(child)

        query = self._search_entry.get_text()
        items = self._store.list_items(query=query)
        target_row: Gtk.ListBoxRow | None = None

        for item in items:
            row = ClipboardRow(
                item,
                on_pin=self._handle_pin,
                on_delete=self._handle_delete,
            )
            self._list_box.append(row)
            if selected_id is not None and item.id == selected_id:
                target_row = row

        if target_row is None:
            target_row = self._list_box.get_row_at_index(0)
        if target_row is not None:
            self._list_box.select_row(target_row)

    def _selected_row(self) -> ClipboardRow | None:
        row = self._list_box.get_selected_row()
        return row if isinstance(row, ClipboardRow) else None

    def _selected_item_id(self) -> int | None:
        row = self._selected_row()
        return row.item.id if row else None

    def _move_selection(self, delta: int) -> None:
        current = self._selected_row()
        if current is None:
            first = self._list_box.get_row_at_index(0)
            if first is not None:
                self._list_box.select_row(first)
            return
        idx = current.get_index() + delta
        if idx < 0:
            idx = 0
        nxt = self._list_box.get_row_at_index(idx)
        if nxt is not None:
            self._list_box.select_row(nxt)
            nxt.grab_focus()

    def _activate_selected(self) -> None:
        row = self._selected_row()
        if row is not None:
            self._on_select_item(row.item)

    def _on_row_activated(self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if isinstance(row, ClipboardRow):
            self._on_select_item(row.item)

    def _handle_pin(self, item_id: int) -> None:
        self._store.toggle_pinned(item_id)
        self.refresh_list()

    def _handle_delete(self, item_id: int) -> None:
        self._store.delete_item(item_id)
        self.refresh_list()

    def _confirm_clear_all(self) -> None:
        self._suppress_auto_close = True
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading="Clear clipboard history?",
            body="All unpinned items will be deleted. Pinned items will stay safe.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear", "Clear unpinned")
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(_dlg: Adw.MessageDialog, response: str) -> None:
            if response == "clear":
                self._store.clear_unpinned()
                self.refresh_list()
            self._suppress_auto_close = False
            self._shown_at = time.monotonic()
            self._search_entry.grab_focus()

        dialog.connect("response", _on_response)
        dialog.present()

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)

        if keyval == Gdk.KEY_Escape:
            self.close_popup()
            return True

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._activate_selected()
            return True

        if keyval == Gdk.KEY_Up:
            self._move_selection(-1)
            return True

        if keyval == Gdk.KEY_Down:
            self._move_selection(1)
            return True

        if ctrl and keyval in (Gdk.KEY_p, Gdk.KEY_P):
            row = self._selected_row()
            if row is not None:
                self._handle_pin(row.item.id)
            return True

        if keyval == Gdk.KEY_Delete:
            # Allow Delete inside search box only if search text is non-empty & focused
            if self._search_entry.has_focus() and self._search_entry.get_text() and not ctrl:
                return False
            row = self._selected_row()
            if row is not None:
                self._handle_delete(row.item.id)
                return True

        return False

    def _on_is_active_changed(self, _win: Gtk.Window, _pspec: object) -> None:
        if self.is_active() or self._suppress_auto_close:
            return
        # Grace period while compositor/WM transfers focus right after open
        if time.monotonic() - self._shown_at < 0.25:
            return
        self.close_popup()

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        self.hide()
        return True
