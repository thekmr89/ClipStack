"""Unit tests for clipboard URI parsing and backend selection."""

from __future__ import annotations

from clipstack.clipboard import detect_session_type
from clipstack.clipboard.gdk_helpers import parse_uri_list


def test_parse_uri_list_standard() -> None:
    raw = "file:///home/user/My%20Doc.pdf\r\n# comment\r\nfile:///tmp/test.txt\r\n"
    assert parse_uri_list(raw) == ["/home/user/My Doc.pdf", "/tmp/test.txt"]


def test_parse_uri_list_gnome_copied_files() -> None:
    raw = "copy\nfile:///home/user/photo.png\nfile:///home/user/notes.md\n"
    assert parse_uri_list(raw, gnome_copied=True) == [
        "/home/user/photo.png",
        "/home/user/notes.md",
    ]


def test_detect_session_type(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert detect_session_type() == "wayland"
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    assert detect_session_type() == "x11"
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert detect_session_type() == "wayland"
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert detect_session_type() == "x11"
