# ClipStack

A Windows (`Win+V`) style clipboard history manager for Ubuntu GNOME (X11 and Wayland).

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/thekmr89/ClipStack)](https://github.com/thekmr89/ClipStack/releases/latest)
[![Platform](https://img.shields.io/badge/Ubuntu-22.04%2B%20%7C%20GNOME-E95420?logo=ubuntu&logoColor=white)](https://ubuntu.com/)

## Features

- **Clipboard history:** Automatically captures copied text, images, and file lists with deduplication and configurable limits (`5`–`500` items).
- **Pinning:** Pin frequently used items so they stay at the top and survive `Clear all`.
- **Instant search:** Start typing as soon as the popup opens to filter history live.
- **Image support:** Displays thumbnails in the history list and copies images back on selection.
- **Privacy controls:** Ignores password-manager hints (`x-kde-passwordManagerHint` and common secret MIME types), supports excluded apps (`keepassxc`, `bitwarden`, `1password`, `gnome-keyring`, `seahorse` by default), and lets you pause recording or clear unpinned entries anytime.
- **Configurable shortcut:** Global shortcut defaults to `Alt+V` and can be customized with GNOME conflict checking from Settings or the CLI.

## Screenshots

![ClipStack clipboard history popup](docs/images/popup.png)

## Requirements

- **OS & Desktop:** Ubuntu 22.04+ with GNOME (`python3`, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gir1.2-pango-1.0`, `libx11-6`, `xdotool`, `x11-utils` — installed automatically with the `.deb` package).
- **X11:** Fully tested and supported (event-driven XFixes monitoring and auto-paste via `xdotool`).
- **Wayland:** Supported through the bundled GNOME Shell extension (`clipstack-bridge@clipstack.local`, supporting GNOME Shell 42–48) — **experimental** until tested on your Wayland session. Optional packages `wl-clipboard` and `ydotool` improve Wayland copy/paste support.

## Installation

1. Download `clipstack_1.0.0-1_all.deb` from the [Releases page](https://github.com/thekmr89/ClipStack/releases/latest) into your `~/Downloads` folder or `/tmp`.
2. Install it from that folder (avoiding a private root-inaccessible path avoids the harmless `_apt` sandbox permission notice):

```bash
sudo apt install ./clipstack_1.0.0-1_all.deb
```

Or fetch and install the latest release in one line:

```bash
# Using GitHub CLI (gh)
gh release download -R thekmr89/ClipStack -p "*.deb" -D /tmp && sudo apt install /tmp/clipstack_*.deb
```

```bash
# Using wget
wget -P /tmp "$(wget -qO- https://api.github.com/repos/thekmr89/ClipStack/releases/latest | grep -o 'https://[^"]*\.deb' | head -n1)" && sudo apt install /tmp/clipstack_*.deb
```

## First Run

- Press **`Alt+V`** to open the clipboard history popup (or launch **ClipStack** from your app grid / run `clipstack --toggle`).
- **On Wayland:** Enable the bundled GNOME Shell extension, then log out and log back in once so GNOME Shell loads it:

```bash
gnome-extensions enable clipstack-bridge@clipstack.local
```

## Usage

Type immediately to search, or navigate with the keyboard:

| Key | Action |
| --- | --- |
| `Up` / `Down` | Move between clipboard items |
| `Enter` | Copy selected item to the clipboard and paste (or notify if auto-paste is unavailable) |
| `Ctrl+P` | Pin or unpin the selected item |
| `Delete` | Remove the selected item (when the search box is empty) |
| `Esc` | Close the popup |

## Changing the Shortcut

You can change the global shortcut in two ways without logging out:

1. **Settings dialog:** Open the popup (`Alt+V`) and click the gear icon (or run `clipstack --settings`), then click **Change…** next to **Shortcut** to capture a new key combo, or **Reset to default (Alt+V)**. ClipStack validates the combo and warns if it conflicts with an existing GNOME shortcut.
2. **Command line:**

```bash
clipstack --set-shortcut "<Ctrl><Alt>v"
clipstack --reset-shortcut
```

> **Note:** Some applications use `Alt+V` for their **View** menu. If that conflicts with apps you use, switch to another combination such as `Ctrl+Alt+V`.

## Privacy

- History is stored **unencrypted** locally in `~/.local/share/clipstack/history.db` (directory mode `0700`, file mode `0600`). Settings are stored in `~/.config/clipstack/settings.json` (`0600`).
- Entries flagged by password managers (`x-kde-passwordManagerHint` and related secret MIME types) and apps matching your excluded-apps list are ignored.
- **Pause recording:** Click the pause icon (`⏸`) in the popup header, or toggle **Pause clipboard recording** under **Settings → Privacy & Status**.
- **Clear history:** Click **Clear all** in the popup header to delete all unpinned items (pinned items remain), or delete individual entries with `Delete` or the trash button.

## Troubleshooting

- **Check daemon and service status:**

```bash
clipstack --status
systemctl --user status clipstack
```

To inspect live daemon logs:

```bash
journalctl --user -u clipstack.service -f
```

- **Shortcut not opening the popup:** Verify the GNOME custom keybinding is registered to `/usr/bin/clipstack --toggle`, or re-apply it:

```bash
gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings
gsettings list-recursively org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/clipstack/
clipstack --setup-hotkey
```

- **GNOME extension not loading (Wayland):** Check its state, enable it, and log out and back in once:

```bash
gnome-extensions info clipstack-bridge@clipstack.local
gnome-extensions enable clipstack-bridge@clipstack.local
```

## Uninstall

Remove the package while keeping your settings and clipboard history:

```bash
sudo apt remove clipstack
```

Purge the package along with ClipStack's GNOME keybinding and system configuration (other custom GNOME keybindings are preserved):

```bash
sudo apt purge clipstack
```

To also remove local history and user settings from your home directory:

```bash
rm -rf ~/.local/share/clipstack ~/.config/clipstack
```

## Building from Source & Contributing

```bash
# Run lint (ruff + black) and pytest
make check

# Build the .deb package into dist/
make deb
```

Contributions are welcome! Fork the repository, create a feature branch, make sure `make check` passes, and open a pull request on [GitHub](https://github.com/thekmr89/ClipStack).

## License

MIT — see [LICENSE](LICENSE).
