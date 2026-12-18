"""Command-line entrypoint for ClipStack."""

from __future__ import annotations

import argparse
import json
import logging
import sys

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from clipstack import APP_ID, __version__  # noqa: E402
from clipstack.clipboard import detect_session_type  # noqa: E402
from clipstack.config import DEFAULT_SHORTCUT, get_db_path, load_settings  # noqa: E402
from clipstack.hotkey import (  # noqa: E402
    apply_gnome_hotkey,
    apply_shortcut_change,
    format_shortcut_human,
    remove_gnome_hotkey,
    sync_autostart,
)
from clipstack.storage import ClipboardStore  # noqa: E402


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(levelname)s %(name)s: %(message)s",
    )


def _is_daemon_running() -> bool:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", (APP_ID,)),
            GLib.VariantType("(b)"),
            Gio.DBusCallFlags.NONE,
            500,
            None,
        )
        return bool(res.unpack()[0])
    except Exception as exc:
        logging.getLogger(__name__).debug("D-Bus NameHasOwner check failed: %s", exc)
        return False


def _print_status() -> int:
    settings = load_settings()
    db_path = get_db_path()
    stats = {"total": 0, "pinned": 0, "unpinned": 0}
    if db_path.exists():
        store = ClipboardStore(db_path)
        try:
            stats = store.stats()
        finally:
            store.close()
    payload = {
        "version": __version__,
        "session_type": detect_session_type(),
        "daemon_running": _is_daemon_running(),
        "shortcut": settings.shortcut,
        "paused": settings.paused,
        "autostart": settings.autostart,
        "db_path": str(db_path),
        "history_stats": stats,
    }
    print(json.dumps(payload, indent=2))
    return 0


def _notify_daemon_reload() -> None:
    if not _is_daemon_running():
        return
    try:
        from clipstack.daemon import ClipStackApplication

        app = ClipStackApplication(headless_daemon=True)
        app.run([sys.argv[0], "--reload-settings"])
    except Exception as exc:
        logging.getLogger(__name__).debug("Failed to notify daemon to reload settings: %s", exc)


def _handle_shortcut_command(raw_combo: str, *, is_reset: bool = False) -> int:
    try:
        saved, conflicts, ok = apply_shortcut_change(raw_combo)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    human = format_shortcut_human(saved.shortcut)
    for conflict in conflicts:
        print(
            f"Warning: {human} conflicts with existing GNOME shortcut: {conflict.description}",
            file=sys.stderr,
        )

    if not ok:
        print("Error: Failed to update GNOME keybinding via gsettings.", file=sys.stderr)
        return 1

    _notify_daemon_reload()
    if is_reset:
        print(f"Shortcut reset to default: {human} ({saved.shortcut})")
    else:
        print(f"Shortcut set to {human} ({saved.shortcut})")
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    parser = argparse.ArgumentParser(
        prog="clipstack",
        description="Win+V style clipboard history manager for Ubuntu GNOME",
    )
    parser.add_argument("--version", action="version", version=f"clipstack {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    parser.add_argument("--daemon", action="store_true", help="Run background clipboard daemon")
    parser.add_argument("--toggle", action="store_true", help="Toggle clipboard history popup")
    parser.add_argument("--show", action="store_true", help="Show clipboard history popup")
    parser.add_argument("--hide", action="store_true", help="Hide clipboard history popup")
    parser.add_argument("--settings", action="store_true", help="Open settings window")
    parser.add_argument("--quit", action="store_true", help="Stop running daemon")
    parser.add_argument("--status", action="store_true", help="Print daemon & history status")
    parser.add_argument(
        "--setup-hotkey",
        action="store_true",
        help="Register GNOME global shortcut and autostart for current user",
    )
    parser.add_argument(
        "--remove-hotkey",
        action="store_true",
        help="Remove GNOME global shortcut and restore default bindings",
    )
    parser.add_argument(
        "--set-shortcut",
        metavar="COMBO",
        help="Validate and set global shortcut (e.g. '<Ctrl><Alt>v')",
    )
    parser.add_argument(
        "--reset-shortcut",
        action="store_true",
        help="Reset global shortcut to default (<Alt>v)",
    )

    args = parser.parse_args(raw_argv)
    _configure_logging(args.verbose)

    if args.status:
        return _print_status()

    if args.set_shortcut is not None:
        return _handle_shortcut_command(args.set_shortcut, is_reset=False)

    if args.reset_shortcut:
        return _handle_shortcut_command(DEFAULT_SHORTCUT, is_reset=True)

    if args.setup_hotkey:
        settings = load_settings()
        ok = apply_gnome_hotkey(settings)
        sync_autostart(settings.autostart)
        return 0 if ok else 1

    if args.remove_hotkey:
        settings = load_settings()
        remove_gnome_hotkey(settings)
        sync_autostart(False)
        return 0

    if args.quit and not _is_daemon_running():
        return 0

    from clipstack.daemon import ClipStackApplication

    app = ClipStackApplication(headless_daemon=args.daemon)
    # Forward recognized Gio.Application flags only
    forward_flags = [
        f
        for f in raw_argv
        if f
        in {
            "--daemon",
            "-d",
            "--toggle",
            "-t",
            "--show",
            "--hide",
            "--settings",
            "-s",
            "--quit",
            "-q",
        }
    ]
    return app.run([sys.argv[0], *forward_flags])


if __name__ == "__main__":
    raise SystemExit(main())
