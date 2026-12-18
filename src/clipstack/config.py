"""Configuration and XDG path management for ClipStack."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from clipstack import APP_NAME

logger = logging.getLogger(__name__)

DEFAULT_SHORTCUT = "<Alt>v"

DEFAULT_EXCLUDED_APPS = [
    "keepassxc",
    "bitwarden",
    "1password",
    "gnome-keyring",
    "seahorse",
]


def get_data_dir() -> Path:
    """Return the XDG data directory for ClipStack, ensuring 0700 permissions."""
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def get_config_dir() -> Path:
    """Return the XDG config directory for ClipStack, ensuring 0700 permissions."""
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def get_db_path() -> Path:
    """Return the SQLite database path."""
    return get_data_dir() / "history.db"


def get_config_path() -> Path:
    """Return the settings JSON file path."""
    return get_config_dir() / "settings.json"


@dataclass
class Settings:
    """User-configurable ClipStack settings."""

    shortcut: str = DEFAULT_SHORTCUT
    max_history: int = 50
    max_item_bytes: int = 5 * 1024 * 1024
    capture_images: bool = True
    capture_files: bool = True
    autostart: bool = True
    paused: bool = False
    theme: str = "system"  # "system" | "light" | "dark"
    auto_paste: bool = True
    excluded_apps: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_APPS))
    previous_message_tray_binding: list[str] | None = None

    def normalized(self) -> Settings:
        """Return a copy with clamped/validated bounds."""
        theme = self.theme if self.theme in {"system", "light", "dark"} else "system"
        max_history = max(5, min(500, int(self.max_history)))
        max_item_bytes = max(64 * 1024, min(50 * 1024 * 1024, int(self.max_item_bytes)))
        shortcut = (self.shortcut or DEFAULT_SHORTCUT).strip()
        excluded = [str(x).strip().lower() for x in self.excluded_apps if str(x).strip()]
        return Settings(
            shortcut=shortcut,
            max_history=max_history,
            max_item_bytes=max_item_bytes,
            capture_images=bool(self.capture_images),
            capture_files=bool(self.capture_files),
            autostart=bool(self.autostart),
            paused=bool(self.paused),
            theme=theme,
            auto_paste=bool(self.auto_paste),
            excluded_apps=excluded,
            previous_message_tray_binding=(
                list(self.previous_message_tray_binding)
                if self.previous_message_tray_binding is not None
                else None
            ),
        )


def load_settings(path: Path | None = None) -> Settings:
    """Load settings from JSON file, falling back to defaults on missing or invalid data."""
    cfg_path = path or get_config_path()
    if not cfg_path.exists():
        return Settings().normalized()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return Settings().normalized()
        known = {k: v for k, v in raw.items() if k in Settings.__dataclass_fields__}
        return Settings(**known).normalized()
    except Exception as exc:
        logger.warning("Failed to load settings from %s: %s", cfg_path, exc)
        return Settings().normalized()


def save_settings(settings: Settings, path: Path | None = None) -> Settings:
    """Persist normalized settings atomically with 0600 permissions."""
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg_path.parent, 0o700)
    norm = settings.normalized()
    tmp_path = cfg_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(asdict(norm), indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(cfg_path)
    os.chmod(cfg_path, 0o600)
    return norm
