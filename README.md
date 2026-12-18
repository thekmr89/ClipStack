# ClipStack

A Win+V style clipboard history manager for Ubuntu 22.04 and 24.04+ GNOME (Wayland and X11), built with Python 3, GTK4, Libadwaita, and SQLite.

## Architecture & Wayland/X11 Tradeoffs

- **Single-instance daemon:** `Gio.Application` (`org.clipstack.ClipStack`) holds the session bus name and keeps clipboard ownership alive in the background. `clipstack --toggle` signals the running instance over D-Bus without cold-start latency.
- **X11 clipboard monitoring (`X11ClipboardBackend`):** Uses GTK4 `GdkX11Clipboard` (XFixes selection notifications, zero polling) plus a lightweight `libX11` raw `TARGETS` inspector so non-MIME atoms like `x-kde-passwordManagerHint` are detected reliably. Auto-paste uses `xdotool`.
- **Wayland clipboard monitoring (`WaylandClipboardBackend`):** GNOME/Mutter does not implement `wlr-data-control`, so `wl-paste --watch` cannot run in the background. ClipStack ships a minimal GNOME Shell extension (`clipstack-bridge@clipstack.local`, supporting GNOME 42–44 legacy and GNOME 45–48 ESM) that listens to `Meta.Selection` `owner-changed` and emits D-Bus notifications (`org.clipstack.ShellBridge`) to the Python daemon. If the extension is not active yet, it falls back to `Gdk.Clipboard` signals and displays a banner in the popup.
- **Wayland auto-paste:** Uses `ydotool` if available with accessible `uinput`/socket permissions; otherwise sets the clipboard and shows a desktop notification (`"Copied to clipboard — press Ctrl+V to paste"`).
- **Storage & Privacy:** Stored in `~/.local/share/clipstack/history.db` (directory `0700`, file `0600`) with `PRAGMA user_version` migrations. **Note:** History is stored unencrypted locally. Sensitive entries (`x-kde-passwordManagerHint`, `application/x-keepassxc-internal`, etc.) and configured excluded apps are ignored, and clipboard contents are never logged.

## Build & Install (.deb)

```bash
make check   # lint (ruff + black) and pytest
make deb     # builds dist/clipstack_0.1.0-1_all.deb
sudo apt install ./dist/clipstack_0.1.0-1_all.deb
```

On first install from a desktop session, `postinst` installs the GNOME Shell extension, enables `clipstack.service`, and registers `<Super>v` (removing `<Super>v` from `org.gnome.shell.keybindings toggle-message-tray` while keeping `<Super>m`).

## Changing the Hotkey

1. Open the ClipStack popup (`Super+V`) -> click the **Settings** gear icon (or run `clipstack --settings`).
2. Click **Change…** next to *Open Clipboard History* and press your desired shortcut.
3. Or manually via CLI/gsettings: `gsettings set org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/clipstack/ binding '<Control><Alt>v'`.

## Known Limitations (Wayland)

- After first `.deb` installation on a **Wayland** session, you must **log out and log back in once** so GNOME Shell loads the newly installed `clipstack-bridge@clipstack.local` extension.
- Automatic `Ctrl+V` paste injection on Wayland requires `ydotool` + `/dev/uinput` (or `ydotoold` socket) permissions; without it, ClipStack copies the item and shows a paste notification.
- Window centering on Wayland relies on Mutter's default placement for new undecorated windows (`gtk_window_move` does not exist in GTK4/Wayland).

## Troubleshooting

- **Daemon logs:** `journalctl --user -u clipstack.service -f` or run `clipstack --daemon -v`.
- **Check status:** `clipstack --status`.
- **Re-apply hotkey:** `clipstack --setup-hotkey`.
- **Restore default GNOME Super+V tray binding:** `clipstack --remove-hotkey` or `sudo apt purge clipstack`.
