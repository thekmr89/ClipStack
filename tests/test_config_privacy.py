"""Unit tests for config loading/saving and privacy filters."""

from __future__ import annotations

import stat
from pathlib import Path

from clipstack.config import Settings, load_settings, save_settings
from clipstack.privacy import is_excluded_app, is_sensitive_mime_list


def test_settings_roundtrip_and_bounds(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg" / "settings.json"
    s = Settings(shortcut=" <Control><Alt>v ", max_history=9999, theme="invalid", paused=True)
    saved = save_settings(s, cfg)
    assert saved.shortcut == "<Control><Alt>v"
    assert saved.max_history == 500
    assert saved.theme == "system"
    assert saved.paused is True
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600

    loaded = load_settings(cfg)
    assert loaded == saved


def test_load_corrupt_settings_returns_defaults(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    cfg.write_text("{broken json", encoding="utf-8")
    loaded = load_settings(cfg)
    assert loaded.max_history == 50
    assert loaded.shortcut == "<Super>v"


def test_sensitive_mime_detection() -> None:
    assert is_sensitive_mime_list(["text/plain", "x-kde-passwordManagerHint"]) is True
    assert (
        is_sensitive_mime_list(["text/plain", "x-kde-passwordManagerHint"], b"secret\x00") is True
    )
    assert is_sensitive_mime_list(["text/plain", "x-kde-passwordManagerHint"], b"false") is False
    assert is_sensitive_mime_list(["application/x-keepassxc-internal", "text/plain"]) is True
    assert is_sensitive_mime_list(["text/plain;charset=utf-8", "UTF8_STRING"]) is False


def test_excluded_app_matching() -> None:
    excluded = ["keepassxc", "bitwarden"]
    assert is_excluded_app("org.keepassxc.KeePassXC", excluded) is True
    assert is_excluded_app("Bitwarden", excluded) is True
    assert is_excluded_app("firefox", excluded) is False
    assert is_excluded_app(None, excluded) is False
