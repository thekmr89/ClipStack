"""GNOME gsettings custom keybinding & autostart management."""

from __future__ import annotations

import ast
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from clipstack.config import DEFAULT_SHORTCUT, Settings, save_settings

logger = logging.getLogger(__name__)

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_KB_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
CUSTOM_KB_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/clipstack/"
CUSTOM_KB_NAME = "ClipStack Clipboard History"
INSTALLED_LAUNCHER = "/usr/bin/clipstack"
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


def _parse_gsettings_str(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.removeprefix("@s ").strip()
    if not cleaned:
        return ""
    try:
        parsed = ast.literal_eval(cleaned)
        if isinstance(parsed, str):
            return parsed
    except Exception:
        pass
    return cleaned.strip("'\"")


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


def resolve_launcher_path(executable: str | None = None) -> str:
    """Return the executable path to register in GNOME/autostart, never cli.py."""
    if executable:
        candidate = executable.strip()
        if candidate and not candidate.endswith(".py") and Path(candidate).name != "cli.py":
            return os.path.abspath(candidate) if os.path.sep in candidate else candidate
    return INSTALLED_LAUNCHER


def _resolve_toggle_command(executable: str | None = None) -> str:
    return f"{resolve_launcher_path(executable)} --toggle"


def _is_clipstack_keybinding(
    path: str, name: str | None = None, command: str | None = None
) -> bool:
    if path == CUSTOM_KB_PATH:
        return True
    name_low = (name or "").strip().lower()
    cmd_low = (command or "").strip().lower()
    if name_low.startswith("clipstack"):
        return True
    return "clipstack" in cmd_low


def _get_custom_keybinding_fields(path: str) -> tuple[str, str, str]:
    sub_schema = f"{CUSTOM_KB_SCHEMA}:{path}"
    name = _parse_gsettings_str(_run_gsettings(["get", sub_schema, "name"]))
    command = _parse_gsettings_str(_run_gsettings(["get", sub_schema, "command"]))
    binding = _parse_gsettings_str(_run_gsettings(["get", sub_schema, "binding"]))
    return name, command, binding


def _reset_custom_keybinding(path: str) -> None:
    sub_schema = f"{CUSTOM_KB_SCHEMA}:{path}"
    for key in ("name", "command", "binding"):
        _run_gsettings(["reset", sub_schema, key])


def apply_gnome_hotkey(
    settings: Settings,
    *,
    executable: str | None = None,
    persist_settings: bool = True,
) -> bool:
    """Register ClipStack's custom keybinding in GNOME idempotently and repair stale entries."""
    if not shutil.which("gsettings"):
        return False

    shortcut = settings.shortcut or DEFAULT_SHORTCUT
    cmd = _resolve_toggle_command(executable)

    # Resolve conflict with GNOME Shell's toggle-message-tray only if user chose <Super>v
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
    original_list = _parse_gsettings_str_list(existing_raw)

    updated_list: list[str] = []
    seen: set[str] = set()
    stale_clipstack_paths: list[str] = []
    for path in original_list:
        if path in seen:
            continue
        seen.add(path)
        if path == CUSTOM_KB_PATH:
            updated_list.append(path)
            continue
        name, command, _binding = _get_custom_keybinding_fields(path)
        if _is_clipstack_keybinding(path, name, command):
            stale_clipstack_paths.append(path)
            continue
        updated_list.append(path)

    if CUSTOM_KB_PATH not in updated_list:
        updated_list.append(CUSTOM_KB_PATH)

    if updated_list != original_list:
        _run_gsettings(
            [
                "set",
                MEDIA_KEYS_SCHEMA,
                "custom-keybindings",
                _format_gsettings_str_list(updated_list),
            ]
        )

    for stale_path in stale_clipstack_paths:
        _reset_custom_keybinding(stale_path)

    sub_schema = f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}"
    ok1 = _run_gsettings(["set", sub_schema, "name", CUSTOM_KB_NAME]) is not None
    ok2 = _run_gsettings(["set", sub_schema, "command", cmd]) is not None
    ok3 = _run_gsettings(["set", sub_schema, "binding", shortcut]) is not None

    if persist_settings:
        save_settings(settings)
    return ok1 and ok2 and ok3


def repair_gnome_hotkey_if_needed(settings: Settings, *, executable: str | None = None) -> bool:
    """Repair an existing ClipStack GNOME keybinding if it has a broken/legacy command or duplicates."""
    if not shutil.which("gsettings"):
        return False
    expected_cmd = _resolve_toggle_command(executable)
    existing_raw = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    kb_list = _parse_gsettings_str_list(existing_raw)

    clipstack_paths: list[str] = []
    for path in kb_list:
        name, command, _binding = _get_custom_keybinding_fields(path)
        if _is_clipstack_keybinding(path, name, command):
            clipstack_paths.append(path)

    if not clipstack_paths:
        return True

    needs_repair = len(clipstack_paths) != 1 or clipstack_paths[0] != CUSTOM_KB_PATH
    if not needs_repair:
        name, command, binding = _get_custom_keybinding_fields(CUSTOM_KB_PATH)
        if command != expected_cmd or name != CUSTOM_KB_NAME or not binding or "cli.py" in command:
            needs_repair = True

    if needs_repair:
        logger.info("Repairing ClipStack GNOME custom keybinding to %s", expected_cmd)
        return apply_gnome_hotkey(settings, executable=executable, persist_settings=False)
    return True


def remove_gnome_hotkey(settings: Settings | None = None) -> bool:
    """Remove only ClipStack's custom keybinding(s), preserving all others."""
    if not shutil.which("gsettings"):
        return False

    existing_raw = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    kb_list = _parse_gsettings_str_list(existing_raw)
    kept: list[str] = []
    removed: list[str] = []
    for path in kb_list:
        name, command, _binding = _get_custom_keybinding_fields(path)
        if _is_clipstack_keybinding(path, name, command):
            removed.append(path)
        else:
            kept.append(path)

    if removed or kept != kb_list:
        _run_gsettings(
            [
                "set",
                MEDIA_KEYS_SCHEMA,
                "custom-keybindings",
                _format_gsettings_str_list(kept),
            ]
        )

    for path in set([CUSTOM_KB_PATH, *removed]):
        _reset_custom_keybinding(path)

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
        # Restore only if toggle-message-tray was narrowed to ['<Super>m'] by legacy Super+V setup
        tray_raw = _run_gsettings(["get", SHELL_KB_SCHEMA, "toggle-message-tray"])
        tray_list = _parse_gsettings_str_list(tray_raw)
        if tray_list == ["<Super>m"]:
            _run_gsettings(["reset", SHELL_KB_SCHEMA, "toggle-message-tray"])
    return True


def sync_autostart(enabled: bool, executable: str | None = None) -> None:
    """Enable or disable ClipStack user autostart via systemd --user or XDG autostart."""
    exec_cmd = resolve_launcher_path(executable)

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


def repair_autostart_if_needed(enabled: bool, executable: str | None = None) -> None:
    """Repair a stale user autostart desktop file if it still references cli.py."""
    desktop_file = (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "autostart"
        / "clipstack.desktop"
    )
    if not desktop_file.exists():
        return
    try:
        content = desktop_file.read_text(encoding="utf-8")
    except OSError:
        return
    if "cli.py" in content:
        sync_autostart(enabled, executable=executable)
