"""GNOME gsettings custom keybinding & autostart management."""

from __future__ import annotations

import ast
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from clipstack.config import Settings, save_settings

logger = logging.getLogger(__name__)

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_KB_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
CUSTOM_KB_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/clipstack/"
SHELL_KB_SCHEMA = "org.gnome.shell.keybindings"


def format_shortcut_human(accel: str) -> str:
    """Convert GTK/GNOME accelerator string like '<Super>v' to 'Super+V'."""
    if not accel:
        return "Unset"
    mods = re.findall(r"<([^>]+)>", accel)
    key = re.sub(r"<[^>]+>", "", accel)
    pretty_mods = []
    for mod in mods:
        low = mod.lower()
        if low in {"control", "ctrl", "primary"}:
            pretty_mods.append("Ctrl")
        elif low == "super":
            pretty_mods.append("Super")
        elif low in {"alt", "mod1"}:
            pretty_mods.append("Alt")
        elif low == "shift":
            pretty_mods.append("Shift")
        else:
            pretty_mods.append(mod.capitalize())
    key_str = key.upper() if len(key) == 1 else key.capitalize()
    return "+".join([*pretty_mods, key_str]) if pretty_mods else key_str


def _run_gsettings(args: list[str]) -> str | None:
    if not shutil.which("gsettings"):
        return None
    try:
        res = subprocess.run(
            ["gsettings", *args],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if res.returncode != 0:
            logger.debug("gsettings %s failed: %s", args, res.stderr.strip())
            return None
        return res.stdout.strip()
    except Exception as exc:
        logger.debug("gsettings %s error: %s", args, exc)
        return None


def _parse_gsettings_str_list(raw: str | None) -> list[str]:
    if not raw or raw == "@as []":
        return []
    cleaned = raw.removeprefix("@as ").strip()
    try:
        parsed = ast.literal_eval(cleaned)
        if isinstance(parsed, (list, tuple)):
            return [str(x) for x in parsed]
    except Exception:
        pass
    return []


def _format_gsettings_str_list(items: list[str]) -> str:
    if not items:
        return "@as []"
    escaped = ", ".join("'" + s.replace("'", "\\'") + "'" for s in items)
    return f"[{escaped}]"


def _resolve_toggle_command(executable: str | None = None) -> str:
    if executable:
        return f"{executable} --toggle"
    which = shutil.which("clipstack")
    if which:
        return f"{which} --toggle"
    return "clipstack --toggle"


def apply_gnome_hotkey(
    settings: Settings,
    *,
    executable: str | None = None,
    persist_settings: bool = True,
) -> bool:
    """Register ClipStack's custom keybinding in GNOME and resolve Super+V conflicts."""
    if not shutil.which("gsettings"):
        return False

    shortcut = settings.shortcut or "<Super>v"
    cmd = _resolve_toggle_command(executable)

    # Resolve conflict with GNOME Shell's toggle-message-tray if shortcut is <Super>v
    tray_raw = _run_gsettings(["get", SHELL_KB_SCHEMA, "toggle-message-tray"])
    tray_list = _parse_gsettings_str_list(tray_raw)
    if shortcut.lower() == "<super>v":
        if any(b.lower() == "<super>v" for b in tray_list):
            if settings.previous_message_tray_binding is None:
                settings.previous_message_tray_binding = list(tray_list)
            filtered = [b for b in tray_list if b.lower() != "<super>v"]
            _run_gsettings(
                [
                    "set",
                    SHELL_KB_SCHEMA,
                    "toggle-message-tray",
                    _format_gsettings_str_list(filtered),
                ]
            )
            logger.info(
                "Removed <Super>v from %s toggle-message-tray (remaining: %s)",
                SHELL_KB_SCHEMA,
                filtered,
            )
    elif settings.previous_message_tray_binding is not None:
        # User switched away from Super+V; restore original tray binding
        _run_gsettings(
            [
                "set",
                SHELL_KB_SCHEMA,
                "toggle-message-tray",
                _format_gsettings_str_list(settings.previous_message_tray_binding),
            ]
        )
        settings.previous_message_tray_binding = None

    existing_raw = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    kb_list = _parse_gsettings_str_list(existing_raw)
    if CUSTOM_KB_PATH not in kb_list:
        kb_list.append(CUSTOM_KB_PATH)
        _run_gsettings(
            [
                "set",
                MEDIA_KEYS_SCHEMA,
                "custom-keybindings",
                _format_gsettings_str_list(kb_list),
            ]
        )

    sub_schema = f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}"
    ok1 = _run_gsettings(["set", sub_schema, "name", "ClipStack Clipboard History"]) is not None
    ok2 = _run_gsettings(["set", sub_schema, "command", cmd]) is not None
    ok3 = _run_gsettings(["set", sub_schema, "binding", shortcut]) is not None

    if persist_settings:
        save_settings(settings)
    return ok1 and ok2 and ok3


def remove_gnome_hotkey(settings: Settings | None = None) -> bool:
    """Remove ClipStack's custom keybinding and restore toggle-message-tray if overridden."""
    if not shutil.which("gsettings"):
        return False

    existing_raw = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    kb_list = _parse_gsettings_str_list(existing_raw)
    if CUSTOM_KB_PATH in kb_list:
        updated = [p for p in kb_list if p != CUSTOM_KB_PATH]
        _run_gsettings(
            [
                "set",
                MEDIA_KEYS_SCHEMA,
                "custom-keybindings",
                _format_gsettings_str_list(updated),
            ]
        )

    sub_schema = f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}"
    for key in ("name", "command", "binding"):
        _run_gsettings(["reset", sub_schema, key])

    if settings and settings.previous_message_tray_binding is not None:
        _run_gsettings(
            [
                "set",
                SHELL_KB_SCHEMA,
                "toggle-message-tray",
                _format_gsettings_str_list(settings.previous_message_tray_binding),
            ]
        )
    else:
        # If toggle-message-tray only has ['<Super>m'], leave or reset cleanly if requested
        tray_raw = _run_gsettings(["get", SHELL_KB_SCHEMA, "toggle-message-tray"])
        tray_list = _parse_gsettings_str_list(tray_raw)
        if tray_list == ["<Super>m"]:
            _run_gsettings(["reset", SHELL_KB_SCHEMA, "toggle-message-tray"])
    return True


def sync_autostart(enabled: bool, executable: str | None = None) -> None:
    """Enable or disable ClipStack user autostart via systemd --user or XDG autostart."""
    exec_cmd = executable or shutil.which("clipstack") or "clipstack"

    # Manage systemd user unit if installed
    if shutil.which("systemctl"):
        check = subprocess.run(
            ["systemctl", "--user", "cat", "clipstack.service"],
            capture_output=True,
            timeout=1.5,
            check=False,
        )
        if check.returncode == 0:
            action = "enable" if enabled else "disable"
            subprocess.run(
                ["systemctl", "--user", action, "clipstack.service"],
                capture_output=True,
                timeout=2.0,
                check=False,
            )

    # Also keep XDG autostart entry in sync (handles non-systemd sessions or overrides /etc/xdg)
    autostart_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart"
    autostart_dir.mkdir(parents=True, exist_ok=True)
    desktop_file = autostart_dir / "clipstack.desktop"
    system_autostart = Path("/etc/xdg/autostart/clipstack.desktop")

    if enabled:
        # If systemd --user service is enabled, don't duplicate via XDG autostart
        if system_autostart.exists() and desktop_file.exists():
            desktop_file.unlink(missing_ok=True)
            return
        if not system_autostart.exists():
            desktop_file.write_text(
                "\n".join(
                    [
                        "[Desktop Entry]",
                        "Type=Application",
                        "Name=ClipStack",
                        "Comment=Win+V style clipboard history daemon",
                        f"Exec={exec_cmd} --daemon",
                        "Icon=clipstack",
                        "Terminal=false",
                        "Categories=Utility;",
                        "X-GNOME-Autostart-enabled=true",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
    else:
        if system_autostart.exists():
            desktop_file.write_text(
                "[Desktop Entry]\nType=Application\nName=ClipStack\nHidden=true\n",
                encoding="utf-8",
            )
        else:
            desktop_file.unlink(missing_ok=True)
