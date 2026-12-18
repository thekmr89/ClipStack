"""Card row widget for rendering text, image, and file clipboard entries."""

from __future__ import annotations

import time
from collections.abc import Callable

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from clipstack.storage import ClipboardItem  # noqa: E402


def format_relative_time(timestamp: float, now: float | None = None) -> str:
    """Format a Unix timestamp as a concise relative string."""
    ref = now if now is not None else time.time()
    delta = max(0, int(ref - timestamp))
    if delta < 10:
        return "just now"
    if delta < 60:
        return f"{delta}s ago"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    days = delta // 86400
    if days == 1:
        return "yesterday"
    return f"{days}d ago"


class ClipboardRow(Gtk.ListBoxRow):
    """Compact rounded card representing a single ClipboardItem."""

    def __init__(
        self,
        item: ClipboardItem,
        *,
        on_pin: Callable[[int], None],
        on_delete: Callable[[int], None],
    ) -> None:
        super().__init__()
        self.item = item
        self._on_pin = on_pin
        self._on_delete = on_delete

        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        outer.set_hexpand(True)

        body = self._build_content_box(item)
        body.set_hexpand(True)
        outer.append(body)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        actions.set_valign(Gtk.Align.START)

        pin_btn = Gtk.Button.new_from_icon_name("view-pin-symbolic")
        pin_btn.add_css_class("flat")
        pin_btn.add_css_class("circular")
        if item.pinned:
            pin_btn.add_css_class("clip-pin-active")
            pin_btn.set_tooltip_text("Unpin (Ctrl+P)")
        else:
            pin_btn.set_tooltip_text("Pin to top (Ctrl+P)")
        pin_btn.connect("clicked", lambda _b: self._on_pin(self.item.id))

        del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        del_btn.add_css_class("flat")
        del_btn.add_css_class("circular")
        del_btn.set_tooltip_text("Delete (Del)")
        del_btn.connect("clicked", lambda _b: self._on_delete(self.item.id))

        actions.append(pin_btn)
        actions.append(del_btn)
        outer.append(actions)

        self.set_child(outer)

    def _build_content_box(self, item: ClipboardItem) -> Gtk.Box:
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        if item.kind == "image" and item.blob_content:
            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(item.blob_content))
                pic = Gtk.Picture.new_for_paintable(texture)
                pic.set_size_request(76, 52)
                pic.set_can_shrink(True)
                pic.set_content_fit(Gtk.ContentFit.COVER)
                pic.add_css_class("clip-thumb")
                hbox.append(pic)
            except Exception:
                icon = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
                hbox.append(icon)

            lbl = Gtk.Label(label=item.preview_text, xalign=0.0)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_valign(Gtk.Align.CENTER)
            hbox.append(lbl)
            vbox.append(hbox)
        elif item.kind == "files":
            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            icon = Gtk.Image.new_from_icon_name("folder-documents-symbolic")
            icon.set_valign(Gtk.Align.START)
            hbox.append(icon)

            file_summary = "\n".join(item.file_paths[:3])
            if len(item.file_paths) > 3:
                file_summary += f"\n+{len(item.file_paths) - 3} more"
            lbl = Gtk.Label(label=file_summary or item.preview_text, xalign=0.0)
            lbl.set_lines(3)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_wrap(True)
            lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            hbox.append(lbl)
            vbox.append(hbox)
        else:
            snippet = (item.text_content or item.preview_text).strip()
            if len(snippet) > 600:
                snippet = snippet[:600] + "…"
            lbl = Gtk.Label(label=snippet, xalign=0.0)
            lbl.set_lines(3)
            lbl.set_max_width_chars(44)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_wrap(True)
            lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            vbox.append(lbl)

        meta_parts = [format_relative_time(item.updated_at)]
        if item.pinned:
            meta_parts.insert(0, "Pinned")
        if item.source_app:
            meta_parts.append(item.source_app)
        meta_lbl = Gtk.Label(label=" • ".join(meta_parts), xalign=0.0)
        meta_lbl.add_css_class("clip-meta")
        meta_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        vbox.append(meta_lbl)
        return vbox
