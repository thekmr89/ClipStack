"""Clipboard backend factory and exports."""

from __future__ import annotations

import os
from collections.abc import Callable

from clipstack.clipboard.base import ClipboardBackend, ClipboardCapture, PasteResult
from clipstack.clipboard.wayland import WaylandClipboardBackend
from clipstack.clipboard.x11 import X11ClipboardBackend
from clipstack.config import Settings


def detect_session_type() -> str:
    """Detect whether the current desktop session is wayland or x11."""
    session = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if session in {"wayland", "x11"}:
        return session
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    return "x11"


def create_clipboard_backend(get_settings: Callable[[], Settings]) -> ClipboardBackend:
    """Create the appropriate clipboard backend for the active display server."""
    if detect_session_type() == "wayland":
        return WaylandClipboardBackend(get_settings)
    return X11ClipboardBackend(get_settings)


__all__ = [
    "ClipboardBackend",
    "ClipboardCapture",
    "PasteResult",
    "WaylandClipboardBackend",
    "X11ClipboardBackend",
    "create_clipboard_backend",
    "detect_session_type",
]
