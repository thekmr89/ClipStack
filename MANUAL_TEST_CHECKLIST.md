# Manual UI & Session Verification Checklist

Run these checks on both **Ubuntu GNOME X11** and **Ubuntu GNOME Wayland** sessions:

## 1. Background Capture (Unfocused)
- [ ] **Firefox:** Copy text and right-click *Copy Image* -> both appear in ClipStack popup.
- [ ] **Google Chrome / Chromium:** Copy text and *Copy image* -> both appear in ClipStack popup.
- [ ] **VS Code:** Copy multi-line code snippet -> appears truncated to 3 lines in card preview, pastes full text.
- [ ] **GNOME Terminal:** Copy terminal output -> captured; selecting a text item pastes with `Ctrl+Shift+V` on X11.
- [ ] **Nautilus (Files):** Copy one or more files (`Ctrl+C`) -> captured as file list card (`N files: ...`), pasting into Nautilus pastes files.
- [ ] **Password manager (KeePassXC / Bitwarden):** Copy a password -> ignored and not stored in `~/.local/share/clipstack/history.db`.

## 2. Popup UX & Keyboard Navigation
- [ ] Press `Super+V` -> popup opens smoothly (~400x500), centered on active monitor (X11) / compositor-centered (Wayland).
- [ ] Type immediately -> filters items live without clicking search box.
- [ ] `Up`/`Down` navigates cards; `Ctrl+P` toggles pin; `Delete` removes item; `Esc` or clicking outside closes popup.
- [ ] Pinned items stay at top, survive `Clear all` confirmation, and survive `max_history` pruning.

## 3. Packaging Lifecycle (`.deb`)
- [ ] `sudo apt install ./dist/clipstack_0.1.0-1_all.deb`
- [ ] Verify `/usr/bin/clipstack`, `/usr/lib/clipstack`, `/usr/lib/systemd/user/clipstack.service`, `/etc/xdg/autostart/clipstack.desktop`, and `/usr/share/gnome-shell/extensions/clipstack-bridge@clipstack.local/`.
- [ ] Upgrade test: bump version in `debian/changelog` and reinstall cleanly.
- [ ] `sudo apt purge clipstack` -> verify `clipstack` files removed, custom keybinding cleared, and `<Super>v` restored on `toggle-message-tray`.
