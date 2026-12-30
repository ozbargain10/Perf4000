#!/usr/bin/env bash
# Build the Perf4000 Debian package (CLI + GTK app), formerly nkfilm.
#
#   scripts/make_deb.sh            build  -> build/perf4000_<ver>_amd64.deb
#   scripts/make_deb.sh --install  build and install it with apt
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/perf4000/__init__.py")"
ARCH=amd64
PKG=perf4000
STAGE="$ROOT/build/${PKG}_${VERSION}_${ARCH}"
VENV_SITE="$ROOT/venv/lib/python3.13/site-packages"

if [ -z "$VERSION" ]; then echo "no __version__ in perf4000/__init__.py" >&2; exit 1; fi
if [ ! -d "$VENV_SITE/nkscan" ]; then echo "nkscan extension not found in $VENV_SITE" >&2; exit 1; fi

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/lib/perf4000" \
         "$STAGE/usr/bin" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/doc/perf4000"

# python side: our package, the nkfilm compatibility shim, the nkscan extension
# and imagecodecs (none of these are packaged in Debian; imagecodecs is what
# writes zstd and jxl TIFFs)
cp -r "$ROOT/perf4000" "$STAGE/usr/lib/perf4000/"
cp -r "$ROOT/nkfilm" "$STAGE/usr/lib/perf4000/"
cp -r "$VENV_SITE/nkscan" "$STAGE/usr/lib/perf4000/"
cp -r "$VENV_SITE/imagecodecs" "$STAGE/usr/lib/perf4000/"
cp -r "$VENV_SITE/imagecodecs.libs" "$STAGE/usr/lib/perf4000/"
find "$STAGE/usr/lib/perf4000" -name '__pycache__' -prune -exec rm -rf {} +

cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: graphics
Priority: optional
Architecture: $ARCH
Depends: python3 (>= 3.13), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, python3-numpy, python3-scipy, python3-pil, python3-tifffile
Provides: nkfilm
Conflicts: nkfilm
Replaces: nkfilm
Maintainer: Dylan <dylan@m90q.local>
Homepage: https://github.com/ozbargain10/Perf4000
Description: Nikon Coolscan LS-4000 ED scanner control (formerly nkfilm)
 Perf4000 drives a Nikon Super Coolscan 4000 ED (LS-4000) over FireWire from
 the command line and a GTK 3 desktop application: strip preview, per-frame
 feed offsets, 4000 dpi 16-bit RGB TIFF with the infrared plane, a dust
 clean, and an HTTP API for clients on other machines.
 Built on Debian 13 (Trixie), amd64; written for the LS-4000 over FireWire.
 The old nkfilm command and python package name are kept as aliases.
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
# the package was called nkfilm before 0.4.3: drop its desktop entry and icon
rm -f /usr/share/applications/nkfilm.desktop
rm -f /usr/share/icons/hicolor/scalable/apps/nkfilm.svg
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
exit 0
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

cat > "$STAGE/usr/bin/perf4000" <<'EOF'
#!/bin/sh
export PYTHONPATH=/usr/lib/perf4000${PYTHONPATH:+:$PYTHONPATH}
exec /usr/bin/python3 -m perf4000 "$@"
EOF
chmod 0755 "$STAGE/usr/bin/perf4000"

cat > "$STAGE/usr/bin/perf4000-gui" <<'EOF'
#!/bin/sh
export PYTHONPATH=/usr/lib/perf4000${PYTHONPATH:+:$PYTHONPATH}
exec /usr/bin/python3 -m perf4000 gui "$@"
EOF
chmod 0755 "$STAGE/usr/bin/perf4000-gui"

# thin aliases under the old name
cat > "$STAGE/usr/bin/nkfilm" <<'EOF'
#!/bin/sh
# old name: see perf4000
exec perf4000 "$@"
EOF
chmod 0755 "$STAGE/usr/bin/nkfilm"

cat > "$STAGE/usr/bin/nkfilm-gui" <<'EOF'
#!/bin/sh
# old name: see perf4000-gui
exec perf4000-gui "$@"
EOF
chmod 0755 "$STAGE/usr/bin/nkfilm-gui"

cat > "$STAGE/usr/share/applications/perf4000.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Perf4000
Comment=Drive the Nikon Coolscan LS-4000 ED
Exec=perf4000-gui %f
Terminal=false
Categories=Graphics;Scanning;
Icon=perf4000
StartupNotify=true
EOF

# icons: the pixmap sizes plus the scalable SVG, theme name "perf4000"
for s in 16 24 32 48 64 128 256 512; do
    mkdir -p "$STAGE/usr/share/icons/hicolor/${s}x${s}/apps"
    cp "$ROOT/assets/perf4000-${s}.png" "$STAGE/usr/share/icons/hicolor/${s}x${s}/apps/perf4000.png"
done
mkdir -p "$STAGE/usr/share/icons/hicolor/scalable/apps"
cp "$ROOT/assets/perf4000.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/perf4000.svg"

cp "$ROOT/README.md" "$STAGE/usr/share/doc/perf4000/README.md"
cat > "$STAGE/usr/share/doc/perf4000/copyright" <<'EOF'
Perf4000 (formerly nkfilm) - local software for the Nikon LS-4000 ED. No upstream licence.
EOF

dpkg-deb --root-owner-group --build "$STAGE" "$ROOT/build/${PKG}_${VERSION}_${ARCH}.deb"
echo "built $ROOT/build/${PKG}_${VERSION}_${ARCH}.deb"

if [ "${1:-}" = "--install" ]; then
    sudo -n apt-get install -y "$ROOT/build/${PKG}_${VERSION}_${ARCH}.deb"
fi
