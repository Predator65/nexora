#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n "s/^VERSION = '\([^']*\)'/\1/p" nexora.py)
root=$(mktemp -d)
chmod 755 "$root"
trap 'rm -rf "$root"' EXIT HUP INT TERM
install -d "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/nexora" "$root/usr/share/applications" "$root/usr/share/icons/hicolor/128x128/apps" "$root/usr/share/doc/nexora" dist
install -m 644 nexora.py nexora_settings.py "$root/usr/share/nexora/"
printf '%s\n' '#!/bin/sh' 'exec /usr/bin/python3 /usr/share/nexora/nexora.py "$@"' > "$root/usr/bin/nexora"
chmod 755 "$root/usr/bin/nexora"
install -m 644 packaging/nexora.desktop "$root/usr/share/applications/nexora.desktop"
install -m 644 assets/nexora.png "$root/usr/share/icons/hicolor/128x128/apps/nexora.png"
install -m 644 README.md "$root/usr/share/doc/nexora/README.md"
extension=nexora@predator65.github.io
extension_path="$root/usr/share/gnome-shell/extensions/$extension"
install -d "$extension_path"
install -m 644 "extensions/$extension/metadata.json" "extensions/$extension/extension.js" "extensions/$extension/stylesheet.css" "$extension_path/"
cat > "$root/DEBIAN/control" <<CONTROL
Package: nexora
Version: $version
Architecture: all
Maintainer: Nexora Contributors <nexora@users.noreply.github.com>
Depends: python3 (>= 3.9), python3-pyqt6, python3-gi, gir1.2-glib-2.0, libx11-6, libxi6
Recommends: libnotify-bin
Section: utils
Priority: optional
Description: Native desktop activity capsule for Linux
 Nexora combines MPRIS media controls and focus timers in a small
 animated desktop overlay with a terminal control interface.
CONTROL
cat > "$root/usr/share/doc/nexora/copyright" <<'COPYRIGHT'
Nexora contributors
License: GPL-3+
On Debian systems, the complete license text is in /usr/share/common-licenses/GPL-3.
COPYRIGHT
printf '%s\n' "nexora ($version) unstable; urgency=medium" '' '  * Initial public release.' '' ' -- Nexora Contributors <nexora@users.noreply.github.com>  Wed, 30 Dec 2026 00:00:00 +0000' | gzip -n > "$root/usr/share/doc/nexora/changelog.gz"
dpkg-deb --root-owner-group --build "$root" "dist/nexora_${version}_all.deb"
