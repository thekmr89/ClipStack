"""GTK4 CSS styling and Libadwaita theme helpers for ClipStack."""

from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

POPUP_CSS = """
.clipstack-popup {
    border-radius: 14px;
    border: 1px solid alpha(@window_fg_color, 0.14);
    background-color: @window_bg_color;
}

.clipstack-header {
    padding: 8px 10px 4px 12px;
}

.clipstack-title {
    font-weight: 700;
    font-size: 1.0em;
}

.clipstack-search {
    margin: 4px 10px 8px 10px;
}

.clipstack-list {
    background-color: transparent;
    padding: 0 8px 8px 8px;
}

.clipstack-list > row {
    border-radius: 10px;
    margin: 3px 0;
    padding: 8px 10px;
    background-color: alpha(@view_bg_color, 0.85);
    border: 1px solid alpha(@window_fg_color, 0.08);
    transition: background-color 120ms ease, border-color 120ms ease;
}

.clipstack-list > row:hover {
    background-color: alpha(@accent_bg_color, 0.10);
    border-color: alpha(@accent_color, 0.30);
}

.clipstack-list > row:selected {
    background-color: alpha(@accent_bg_color, 0.18);
    border-color: alpha(@accent_color, 0.65);
}

.clip-meta {
    font-size: 0.80em;
    opacity: 0.68;
}

.clip-pin-active {
    color: @accent_color;
}

.clip-thumb {
    border-radius: 6px;
    border: 1px solid alpha(@window_fg_color, 0.12);
}

.clip-banner {
    margin: 0 10px 6px 10px;
    padding: 6px 10px;
    border-radius: 8px;
    background-color: alpha(@warning_bg_color, 0.22);
    font-size: 0.82em;
}

.clip-footer {
    padding: 4px 12px 8px 12px;
    font-size: 0.78em;
    opacity: 0.65;
}
"""

_css_loaded = False


def ensure_css_loaded() -> None:
    """Register ClipStack's CSS provider once for the default GDK display."""
    global _css_loaded
    if _css_loaded:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(POPUP_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_loaded = True


def apply_theme_preference(theme: str) -> None:
    """Apply system, light, or dark theme via Adw.StyleManager."""
    mgr = Adw.StyleManager.get_default()
    if theme == "light":
        mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
    elif theme == "dark":
        mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    else:
        mgr.set_color_scheme(Adw.ColorScheme.DEFAULT)
