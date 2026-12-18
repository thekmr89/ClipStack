#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_NAME="clipstack"
VERSION="$(dpkg-parsechangelog -l "$ROOT_DIR/debian/changelog" -S Version 2>/dev/null || echo "0.1.0-1")"
ARCH="all"
STAGE_DIR="$ROOT_DIR/build/deb/${PKG_NAME}_${VERSION}_${ARCH}"
OUT_DIR="$ROOT_DIR/dist"

rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR/DEBIAN" "$OUT_DIR"

# Install runtime payload
install -d "$STAGE_DIR/usr/lib/clipstack"
cp -r "$ROOT_DIR/src/clipstack" "$STAGE_DIR/usr/lib/clipstack/"
find "$STAGE_DIR/usr/lib/clipstack" -type d -name "__pycache__" -exec rm -rf {} +
chmod -R u=rwX,go=rX "$STAGE_DIR/usr/lib/clipstack"

install -d "$STAGE_DIR/usr/bin"
install -m 0755 "$ROOT_DIR/scripts/clipstack-launcher" "$STAGE_DIR/usr/bin/clipstack"

install -d "$STAGE_DIR/usr/share/applications"
install -m 0644 "$ROOT_DIR/data/clipstack.desktop" "$STAGE_DIR/usr/share/applications/clipstack.desktop"

install -d "$STAGE_DIR/etc/xdg/autostart"
install -m 0644 "$ROOT_DIR/data/clipstack-autostart.desktop" "$STAGE_DIR/etc/xdg/autostart/clipstack.desktop"

install -d "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps"
install -m 0644 "$ROOT_DIR/data/clipstack.svg" "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps/clipstack.svg"

install -d "$STAGE_DIR/usr/lib/systemd/user"
install -m 0644 "$ROOT_DIR/data/clipstack.service" "$STAGE_DIR/usr/lib/systemd/user/clipstack.service"

install -d "$STAGE_DIR/usr/share/clipstack/gnome-extension/clipstack-bridge@clipstack.local"
install -m 0644 "$ROOT_DIR/gnome-extension/clipstack-bridge@clipstack.local/"* \
    "$STAGE_DIR/usr/share/clipstack/gnome-extension/clipstack-bridge@clipstack.local/"

install -d "$STAGE_DIR/usr/share/man/man1"
gzip -9n -c "$ROOT_DIR/data/clipstack.1" > "$STAGE_DIR/usr/share/man/man1/clipstack.1.gz"
chmod 0644 "$STAGE_DIR/usr/share/man/man1/clipstack.1.gz"

install -d "$STAGE_DIR/usr/share/doc/$PKG_NAME"
install -m 0644 "$ROOT_DIR/debian/copyright" "$STAGE_DIR/usr/share/doc/$PKG_NAME/copyright"
gzip -9n -c "$ROOT_DIR/debian/changelog" > "$STAGE_DIR/usr/share/doc/$PKG_NAME/changelog.Debian.gz"
chmod 0644 "$STAGE_DIR/usr/share/doc/$PKG_NAME/changelog.Debian.gz"

INSTALLED_SIZE="$(du -sk "$STAGE_DIR/usr" "$STAGE_DIR/etc" | awk '{sum += $1} END {print sum}')"

cat > "$STAGE_DIR/DEBIAN/control" <<EOF
Package: $PKG_NAME
Version: $VERSION
Architecture: $ARCH
Maintainer: ClipStack Maintainers <maintainers@clipstack.local>
Installed-Size: $INSTALLED_SIZE
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-pango-1.0, libx11-6, xdotool, x11-utils
Recommends: wl-clipboard, ydotool
Section: utils
Priority: optional
Description: Win+V style clipboard history manager for Ubuntu GNOME
 ClipStack is an event-driven GTK4/Libadwaita clipboard history manager
 supporting both X11 and Wayland GNOME sessions. It captures text, images,
 and file-path lists in a local SQLite store (0600 permissions), supports
 pinning, instant search, password-manager filtering, and customizable
 global shortcut activation (default: Alt+V).
EOF

install -m 0644 "$ROOT_DIR/debian/conffiles" "$STAGE_DIR/DEBIAN/conffiles"
for script in postinst prerm postrm; do
    sed '/^#DEBHELPER#/d' "$ROOT_DIR/debian/$script" > "$STAGE_DIR/DEBIAN/$script"
    chmod 0755 "$STAGE_DIR/DEBIAN/$script"
done

DEB_OUT="$OUT_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$STAGE_DIR" "$DEB_OUT"
echo "Built package: $DEB_OUT"
