"""GNOME gsettings custom keybinding & autostart management."""

from __future__ import annotations

import ast
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from clipstack.config import DEFAULT_SHORTCUT, Settings, load_settings, save_settings  # noqa: E402

logger = logging.getLogger(__name__)

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_KB_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
CUSTOM_KB_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/clipstack/"
CUSTOM_KB_NAME = "ClipStack Clipboard History"
INSTALLED_LAUNCHER = "/usr/bin/clipstack"
SHELL_KB_SCHEMA = "org.gnome.shell.keybindings"
GNOME_KEYBINDING_SCHEMAS = (
    "org.gnome.desktop.wm.keybindings",
    "org.gnome.shell.keybindings",
    "org.gnome.mutter.keybindings",
    "org.gnome.mutter.wayland.keybindings",
    "org.gnome.settings-daemon.plugins.media-keys",
    "org.gnome.shell.extensions.tiling-assistant",
    "org.gnome.shell.extensions.dash-to-dock",
)

_MODIFIER_KEYVALS = frozenset(
    {
        Gdk.KEY_Shift_L,
        Gdk.KEY_Shift_R,
        Gdk.KEY_Control_L,
        Gdk.KEY_Control_R,
        Gdk.KEY_Alt_L,
        Gdk.KEY_Alt_R,
        Gdk.KEY_Super_L,
        Gdk.KEY_Super_R,
        Gdk.KEY_Meta_L,
        Gdk.KEY_Meta_R,
        Gdk.KEY_Hyper_L,
        Gdk.KEY_Hyper_R,
        Gdk.KEY_Caps_Lock,
        Gdk.KEY_Num_Lock,
        Gdk.KEY_ISO_Level3_Shift,
    }
)

_NON_SHIFT_MODIFIERS = (
    Gdk.ModifierType.CONTROL_MASK
    | Gdk.ModifierType.ALT_MASK
    | Gdk.ModifierType.SUPER_MASK
    | Gdk.ModifierType.META_MASK
    | Gdk.ModifierType.HYPER_MASK
)

_PLUS_MOD_MAP = {
    "ctrl": "<Control>",
    "control": "<Control>",
    "primary": "<Control>",
    "alt": "<Alt>",
    "mod1": "<Alt>",
    "super": "<Super>",
    "win": "<Super>",
    "shift": "<Shift>",
    "meta": "<Meta>",
    "hyper": "<Hyper>",
}


@dataclass(frozen=True)
class ShortcutConflict:
    """Represents a conflicting GNOME shortcut found in gsettings."""

    schema: str
    key: str
    binding: str
    description: str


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


def _preprocess_shortcut_text(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""
    text = re.sub(r"<mod1>", "<Alt>", text, flags=re.IGNORECASE)
    if "<" not in text and "+" in text:
        parts = [p.strip() for p in text.split("+") if p.strip()]
        if len(parts) >= 2:
            mods: list[str] = []
            for part in parts[:-1]:
                mapped = _PLUS_MOD_MAP.get(part.lower())
                if mapped is None:
                    return text
                mods.append(mapped)
            return "".join(mods) + parts[-1]
    return text


def shortcut_match_key(raw: str) -> tuple[int, int] | None:
    """Parse a shortcut string into a comparable (lower_keyval, modifier_bits) tuple."""
    candidate = _preprocess_shortcut_text(raw)
    if not candidate:
        return None
    ok, keyval, mods = Gtk.accelerator_parse(candidate)
    if not ok or keyval == 0:
        return None
    if keyval == Gdk.KEY_ISO_Left_Tab:
        keyval = Gdk.KEY_Tab
    keyval = Gdk.keyval_to_lower(keyval)
    norm_mods = int(mods & Gtk.accelerator_get_default_mod_mask())
    return keyval, norm_mods


def validate_and_normalize_shortcut(raw: str) -> str:
    """Validate a global shortcut combo and return canonical GTK/GNOME accelerator syntax."""
    candidate = _preprocess_shortcut_text(raw)
    if not candidate:
        raise ValueError("Shortcut cannot be empty.")

    ok, keyval, mods = Gtk.accelerator_parse(candidate)
    if not ok or keyval == 0 or keyval in _MODIFIER_KEYVALS:
        raise ValueError(
            f"Invalid shortcut {raw!r}. Use a key combo like '<Alt>v' or '<Control><Alt>v'."
        )

    if keyval == Gdk.KEY_ISO_Left_Tab:
        keyval = Gdk.KEY_Tab

    mods = mods & Gtk.accelerator_get_default_mod_mask()
    is_function_key = Gdk.KEY_F1 <= keyval <= Gdk.KEY_F12
    if not (mods & _NON_SHIFT_MODIFIERS) and not is_function_key:
        raise ValueError(
            "Shortcut must include Ctrl, Alt, or Super (e.g. '<Alt>v' or '<Control><Alt>v')."
        )

    normalized = Gtk.accelerator_name(Gdk.keyval_to_lower(keyval), mods)
    if not normalized:
        raise ValueError(f"Could not normalize shortcut {raw!r}.")
    return normalized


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


def find_gnome_shortcut_conflicts(accel: str) -> list[ShortcutConflict]:
    """Check GNOME gsettings schemas and other custom keybindings for conflicts."""
    target_key = shortcut_match_key(accel)
    if target_key is None or not shutil.which("gsettings"):
        return []

    schemas_raw = _run_gsettings(["list-schemas"])
    if schemas_raw:
        available = {line.strip() for line in schemas_raw.splitlines() if line.strip()}
        schemas_to_check = [s for s in GNOME_KEYBINDING_SCHEMAS if s in available]
    else:
        schemas_to_check = list(GNOME_KEYBINDING_SCHEMAS)

    conflicts: list[ShortcutConflict] = []
    seen: set[tuple[str, str, str]] = set()

    for schema in schemas_to_check:
        listing = _run_gsettings(["list-recursively", schema])
        if not listing:
            continue
        for line in listing.splitlines():
            parts = line.split(None, 2)
            if len(parts) != 3:
                continue
            _sch, key, val = parts
            if key == "custom-keybindings" or not val.startswith("["):
                continue
            for binding in _parse_gsettings_str_list(val):
                if not binding:
                    continue
                if shortcut_match_key(binding) == target_key:
                    dedup_key = (schema, key, binding)
                    if dedup_key not in seen:
                        seen.add(dedup_key)
                        conflicts.append(
                            ShortcutConflict(
                                schema=schema,
                                key=key,
                                binding=binding,
                                description=f"{schema} {key}",
                            )
                        )

    custom_raw = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    for path in _parse_gsettings_str_list(custom_raw):
        name, command, binding = _get_custom_keybinding_fields(path)
        if _is_clipstack_keybinding(path, name, command):
            continue
        if binding and shortcut_match_key(binding) == target_key:
            dedup_key = (CUSTOM_KB_SCHEMA, path, binding)
            if dedup_key not in seen:
                seen.add(dedup_key)
                label = name or path
                conflicts.append(
                    ShortcutConflict(
                        schema=CUSTOM_KB_SCHEMA,
                        key=path,
                        binding=binding,
                        description=f"Custom shortcut '{label}'",
                    )
                )

    return conflicts


def apply_shortcut_change(
    accel: str,
    *,
    settings: Settings | None = None,
) -> tuple[Settings, list[ShortcutConflict], bool]:
    """Validate, inspect GNOME conflicts, save settings, and apply keybinding immediately."""
    normalized = validate_and_normalize_shortcut(accel)
    conflicts = find_gnome_shortcut_conflicts(normalized)
    cfg = settings if settings is not None else load_settings()
    cfg.shortcut = normalized
    saved = save_settings(cfg)
    ok = apply_gnome_hotkey(saved, persist_settings=True)
    return saved, conflicts, ok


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
