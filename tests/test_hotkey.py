"""Unit tests for GNOME hotkey formatting and gsettings list helpers."""

from __future__ import annotations

from clipstack.hotkey import (
    _format_gsettings_str_list,
    _parse_gsettings_str_list,
    format_shortcut_human,
)


def test_format_shortcut_human() -> None:
    assert format_shortcut_human("<Super>v") == "Super+V"
    assert format_shortcut_human("<Control><Alt>v") == "Ctrl+Alt+V"
    assert format_shortcut_human("<Primary><Shift>c") == "Ctrl+Shift+C"
    assert format_shortcut_human("") == "Unset"


def test_gsettings_str_list_roundtrip() -> None:
    assert _parse_gsettings_str_list("@as []") == []
    assert _parse_gsettings_str_list("['<Super>v', '<Super>m']") == ["<Super>v", "<Super>m"]
    assert _format_gsettings_str_list([]) == "@as []"
    assert _format_gsettings_str_list(["<Super>m"]) == "['<Super>m']"
