"""Unit tests for GNOME hotkey formatting, registration, repair, and gsettings helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

import clipstack.cli as cli
import clipstack.hotkey as hotkey
from clipstack.config import DEFAULT_SHORTCUT, Settings, load_settings
from clipstack.hotkey import (
    CUSTOM_KB_PATH,
    CUSTOM_KB_SCHEMA,
    INSTALLED_LAUNCHER,
    MEDIA_KEYS_SCHEMA,
    SHELL_KB_SCHEMA,
    _format_gsettings_str_list,
    _parse_gsettings_str,
    _parse_gsettings_str_list,
    _resolve_toggle_command,
    apply_gnome_hotkey,
    apply_shortcut_change,
    find_gnome_shortcut_conflicts,
    format_shortcut_human,
    remove_gnome_hotkey,
    repair_gnome_hotkey_if_needed,
    resolve_launcher_path,
    validate_and_normalize_shortcut,
)


def test_format_shortcut_human() -> None:
    assert format_shortcut_human("<Alt>v") == "Alt+V"
    assert format_shortcut_human("<Super>v") == "Super+V"
    assert format_shortcut_human("<Control><Alt>v") == "Ctrl+Alt+V"
    assert format_shortcut_human("<Primary><Shift>c") == "Ctrl+Shift+C"
    assert format_shortcut_human("") == "Unset"


def test_gsettings_str_list_roundtrip() -> None:
    assert _parse_gsettings_str_list("@as []") == []
    assert _parse_gsettings_str_list("['<Super>v', '<Super>m']") == ["<Super>v", "<Super>m"]
    assert _format_gsettings_str_list([]) == "@as []"
    assert _format_gsettings_str_list(["<Super>m"]) == "['<Super>m']"
    assert _parse_gsettings_str("'/usr/bin/clipstack --toggle'") == "/usr/bin/clipstack --toggle"
    assert _parse_gsettings_str("''") == ""


def test_resolve_launcher_never_uses_cli_py() -> None:
    assert resolve_launcher_path() == INSTALLED_LAUNCHER
    assert resolve_launcher_path("/usr/lib/clipstack/clipstack/cli.py") == INSTALLED_LAUNCHER
    assert resolve_launcher_path("cli.py") == INSTALLED_LAUNCHER
    assert _resolve_toggle_command() == "/usr/bin/clipstack --toggle"
    assert (
        _resolve_toggle_command("/usr/lib/clipstack/clipstack/cli.py")
        == "/usr/bin/clipstack --toggle"
    )


class _FakeGSettings:
    def __init__(self, initial: dict[tuple[str, str], str] | None = None) -> None:
        self.data: dict[tuple[str, str], str] = dict(initial or {})
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str | None:
        self.calls.append(list(args))
        op = args[0]
        if op == "get":
            return self.data.get((args[1], args[2]), "''")
        if op == "set":
            val = args[3]
            if not (val.startswith("[") or val.startswith("@")):
                val = "'" + val.replace("'", "\\'") + "'"
            self.data[(args[1], args[2])] = val
            return ""
        if op == "reset":
            self.data.pop((args[1], args[2]), None)
            return ""
        return None


def test_apply_gnome_hotkey_idempotent_preserves_others_and_repairs_bad_entry(
    monkeypatch, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    other_path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
    legacy_path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom1/"
    fake = _FakeGSettings(
        {
            (SHELL_KB_SCHEMA, "toggle-message-tray"): "['<Super>v', '<Super>m']",
            (MEDIA_KEYS_SCHEMA, "custom-keybindings"): _format_gsettings_str_list(
                [other_path, legacy_path]
            ),
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "name"): "'Terminal'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "command"): "'gnome-terminal'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "binding"): "'<Control><Alt>t'",
            (f"{CUSTOM_KB_SCHEMA}:{legacy_path}", "name"): "'ClipStack Clipboard History'",
            (f"{CUSTOM_KB_SCHEMA}:{legacy_path}", "command"): (
                "'/usr/lib/clipstack/clipstack/cli.py --toggle'"
            ),
            (f"{CUSTOM_KB_SCHEMA}:{legacy_path}", "binding"): "'<Super>v'",
        }
    )
    monkeypatch.setattr(hotkey.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(hotkey, "_run_gsettings", fake)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    settings = Settings()
    assert settings.shortcut == "<Alt>v"
    assert apply_gnome_hotkey(settings, persist_settings=True) is True

    kb_list = _parse_gsettings_str_list(fake.data[(MEDIA_KEYS_SCHEMA, "custom-keybindings")])
    assert kb_list == [other_path, CUSTOM_KB_PATH]
    assert fake.data[(f"{CUSTOM_KB_SCHEMA}:{other_path}", "command")] == "'gnome-terminal'"
    assert (
        fake.data[(f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "command")]
        == "'/usr/bin/clipstack --toggle'"
    )
    assert fake.data[(f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "binding")] == "'<Alt>v'"

    # Calling again is idempotent and does not duplicate entries
    assert apply_gnome_hotkey(settings, persist_settings=False) is True
    kb_list2 = _parse_gsettings_str_list(fake.data[(MEDIA_KEYS_SCHEMA, "custom-keybindings")])
    assert kb_list2 == [other_path, CUSTOM_KB_PATH]


def test_repair_gnome_hotkey_fixes_cli_py_command(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    fake = _FakeGSettings(
        {
            (SHELL_KB_SCHEMA, "toggle-message-tray"): "['<Super>v', '<Super>m']",
            (MEDIA_KEYS_SCHEMA, "custom-keybindings"): _format_gsettings_str_list([CUSTOM_KB_PATH]),
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "name"): "'ClipStack Clipboard History'",
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "command"): (
                "'/usr/lib/clipstack/clipstack/cli.py --toggle'"
            ),
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "binding"): "'<Alt>v'",
        }
    )
    monkeypatch.setattr(hotkey.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(hotkey, "_run_gsettings", fake)

    assert repair_gnome_hotkey_if_needed(Settings()) is True
    assert (
        fake.data[(f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "command")]
        == "'/usr/bin/clipstack --toggle'"
    )


def test_remove_gnome_hotkey_leaves_other_bindings_intact(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    other_path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
    fake = _FakeGSettings(
        {
            (SHELL_KB_SCHEMA, "toggle-message-tray"): "['<Super>v', '<Super>m']",
            (MEDIA_KEYS_SCHEMA, "custom-keybindings"): _format_gsettings_str_list(
                [other_path, CUSTOM_KB_PATH]
            ),
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "name"): "'Screenshot'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "command"): "'flameshot gui'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "binding"): "'Print'",
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "name"): "'ClipStack Clipboard History'",
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "command"): "'/usr/bin/clipstack --toggle'",
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "binding"): "'<Alt>v'",
        }
    )
    monkeypatch.setattr(hotkey.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(hotkey, "_run_gsettings", fake)

    assert remove_gnome_hotkey(Settings()) is True
    assert _parse_gsettings_str_list(fake.data[(MEDIA_KEYS_SCHEMA, "custom-keybindings")]) == [
        other_path
    ]
    assert fake.data[(f"{CUSTOM_KB_SCHEMA}:{other_path}", "command")] == "'flameshot gui'"
    assert (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "command") not in fake.data


def test_validate_and_normalize_shortcut() -> None:
    assert validate_and_normalize_shortcut("<Alt>v") == "<Alt>v"
    assert validate_and_normalize_shortcut("<Ctrl><Alt>v") == "<Control><Alt>v"
    assert validate_and_normalize_shortcut("<Primary><Shift>c") == "<Shift><Control>c"
    assert validate_and_normalize_shortcut("Ctrl+Alt+V") == "<Control><Alt>v"
    assert validate_and_normalize_shortcut("<Mod1>v") == "<Alt>v"
    assert validate_and_normalize_shortcut("F9") == "F9"

    for bad in ("", "   ", "v", "<Shift>v", "<Alt>", "not-a-shortcut"):
        with pytest.raises(ValueError):
            validate_and_normalize_shortcut(bad)


def test_find_gnome_shortcut_conflicts(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    other_path = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
    fake = _FakeGSettings(
        {
            (MEDIA_KEYS_SCHEMA, "custom-keybindings"): _format_gsettings_str_list(
                [CUSTOM_KB_PATH, other_path]
            ),
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "name"): "'ClipStack Clipboard History'",
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "command"): "'/usr/bin/clipstack --toggle'",
            (f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "binding"): "'<Alt>v'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "name"): "'My Custom Action'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "command"): "'/usr/bin/true'",
            (f"{CUSTOM_KB_SCHEMA}:{other_path}", "binding"): "'<Control><Shift>k'",
        }
    )

    def _fake_run(args: list[str]) -> str | None:
        if args == ["list-schemas"]:
            return "\n".join([MEDIA_KEYS_SCHEMA, SHELL_KB_SCHEMA])
        if args == ["list-recursively", MEDIA_KEYS_SCHEMA]:
            return (
                f"{MEDIA_KEYS_SCHEMA} terminal ['<Primary><Alt>t']\n"
                f"{MEDIA_KEYS_SCHEMA} custom-keybindings ['{CUSTOM_KB_PATH}', '{other_path}']\n"
            )
        if args == ["list-recursively", SHELL_KB_SCHEMA]:
            return f"{SHELL_KB_SCHEMA} toggle-message-tray ['<Super>v', '<Super>m']\n"
        return fake(args)

    monkeypatch.setattr(hotkey.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(hotkey, "_run_gsettings", _fake_run)

    # Matches <Primary><Alt>t even when queried as <Ctrl><Alt>t
    term_conflicts = find_gnome_shortcut_conflicts("<Ctrl><Alt>t")
    assert len(term_conflicts) == 1
    assert term_conflicts[0].key == "terminal"

    # Matches other custom keybinding
    custom_conflicts = find_gnome_shortcut_conflicts("<Control><Shift>k")
    assert len(custom_conflicts) == 1
    assert "My Custom Action" in custom_conflicts[0].description

    # Does not warn against ClipStack's own keybinding
    assert find_gnome_shortcut_conflicts("<Alt>v") == []


def test_cli_set_and_reset_shortcut(
    monkeypatch, tmp_path: Path, capsys
) -> None:  # type: ignore[no-untyped-def]
    fake = _FakeGSettings(
        {
            (SHELL_KB_SCHEMA, "toggle-message-tray"): "['<Super>v', '<Super>m']",
            (MEDIA_KEYS_SCHEMA, "custom-keybindings"): "@as []",
        }
    )

    def _fake_run(args: list[str]) -> str | None:
        if args == ["list-schemas"]:
            return MEDIA_KEYS_SCHEMA
        if args == ["list-recursively", MEDIA_KEYS_SCHEMA]:
            return f"{MEDIA_KEYS_SCHEMA} terminal ['<Primary><Alt>t']\n"
        return fake(args)

    monkeypatch.setattr(hotkey.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(hotkey, "_run_gsettings", _fake_run)
    monkeypatch.setattr(cli, "_is_daemon_running", lambda: False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    # Invalid shortcut fails cleanly
    assert cli.main(["--set-shortcut", "invalid-combo"]) == 1
    err = capsys.readouterr().err
    assert "Error:" in err

    # Conflicting shortcut warns on stderr but still updates
    assert cli.main(["--set-shortcut", "<Ctrl><Alt>t"]) == 0
    captured = capsys.readouterr()
    assert "Warning:" in captured.err
    assert "Shortcut set to Ctrl+Alt+T" in captured.out
    assert load_settings().shortcut == "<Control><Alt>t"
    assert fake.data[(f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "binding")] == "'<Control><Alt>t'"

    # Non-conflicting <Ctrl><Alt>v
    assert cli.main(["--set-shortcut", "<Ctrl><Alt>v"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "Shortcut set to Ctrl+Alt+V (<Control><Alt>v)" in captured.out
    assert load_settings().shortcut == "<Control><Alt>v"

    # Reset back to default (<Alt>v)
    assert cli.main(["--reset-shortcut"]) == 0
    captured = capsys.readouterr()
    assert "Shortcut reset to default: Alt+V (<Alt>v)" in captured.out
    assert load_settings().shortcut == DEFAULT_SHORTCUT
    assert fake.data[(f"{CUSTOM_KB_SCHEMA}:{CUSTOM_KB_PATH}", "binding")] == "'<Alt>v'"

    # Direct apply_shortcut_change helper also works
    saved, conflicts, ok = apply_shortcut_change("<Ctrl><Shift>v")
    assert ok is True
    assert conflicts == []
    assert saved.shortcut == "<Shift><Control>v"
