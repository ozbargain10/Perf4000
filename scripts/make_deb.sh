#!/usr/bin/env bash
# Build the nkfilm Debian package (CLI + GTK app).
#
#   scripts/make_deb.sh            build  -> build/nkfilm_<ver>_amd64.deb
#   scripts/make_deb.sh --install  build and install it with apt
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/nkfilm/__init__.py")"
ARCH=amd64
PKG=nkfilm
STAGE="$ROOT/build/${PKG}_${VERSION}_${ARCH}"
VENV_SITE="$ROOT/venv/lib/python3.13/site-packages"

if [ -z "$VERSION" ]; then echo "no __version__ in nkfilm/__init__.py" >&2; exit 1; fi
if [ ! -d "$VENV_SITE/nkscan" ]; then echo "nkscan extension not found in $VENV_SITE" >&2; exit 1; fi

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/lib/nkfilm" \
         "$STAGE/usr/bin" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/doc/nkfilm"

# python side: our package + the nkscan extension + imagecodecs (none of these are
# packaged in Debian; imagecodecs is what writes zstd and jxl TIFFs)
cp -r "$ROOT/nkfilm" "$STAGE/usr/lib/nkfilm/"
cp -r "$VENV_SITE/nkscan" "$STAGE/usr/lib/nkfilm/"
cp -r "$VENV_SITE/imagecodecs" "$STAGE/usr/lib/nkfilm/"
cp -r "$VENV_SITE/imagecodecs.libs" "$STAGE/usr/lib/nkfilm/"
find "$STAGE/usr/lib/nkfilm" -name '__pycache__' -prune -exec rm -rf {} +

cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: graphics
Priority: optional
Architecture: $ARCH
Depends: python3 (>= 3.13), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, python3-numpy, python3-scipy, python3-pil, python3-tifffile
Maintainer: Dylan <dylan@m90q.local>
Homepage: https://github.com/ozbargain10/nkfilm
Description: Nikon Coolscan LS-4000 ED scanner control
 nkfilm drives a Nikon Super Coolscan 4000 ED (LS-4000) over FireWire from
 the command line and a GTK 3 desktop application: strip preview, per-frame
 feed offsets, 4000 dpi 16-bit RGB TIFF with the infrared plane, a dust
 clean, and an HTTP API for clients on other machines.
 Built on Debian 13 (Trixie), amd64; written for the LS-4000 over FireWire.
EOF

cat > "$STAGE/usr/bin/nkfilm" <<'EOF'
#!/bin/sh
export PYTHONPATH=/usr/lib/nkfilm${PYTHONPATH:+:$PYTHONPATH}
exec /usr/bin/python3 -m nkfilm "$@"
EOF
chmod 0755 "$STAGE/usr/bin/nkfilm"

cat > "$STAGE/usr/bin/nkfilm-gui" <<'EOF'
#!/bin/sh
export PYTHONPATH=/usr/lib/nkfilm${PYTHONPATH:+:$PYTHONPATH}
exec /usr/bin/python3 -m nkfilm gui "$@"
EOF
chmod 0755 "$STAGE/usr/bin/nkfilm-gui"

cat > "$STAGE/usr/share/applications/nkfilm.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Perf4000
Comment=Drive the Nikon Coolscan LS-4000 ED
Exec=nkfilm-gui
Terminal=false
Categories=Graphics;Scanning;
Icon=perf4000
StartupNotify=true
EOF

# icon: scalable SVG plus the pixmap sizes, as the hicolor theme name "nkfilm"
for s in 16 24 32 48 64 128 256 512; do
    mkdir -p "$STAGE/usr/share/icons/hicolor/${s}x${s}/apps"
    cp "$ROOT/assets/perf4000-${s}.png" "$STAGE/usr/share/icons/hicolor/${s}x${s}/apps/perf4000.png"
    cp "$ROOT/assets/nkfilm-${s}.png" "$STAGE/usr/share/icons/hicolor/${s}x${s}/apps/nkfilm.png"
done
mkdir -p "$STAGE/usr/share/icons/hicolor/scalable/apps"
cp "$ROOT/assets/nkfilm.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/nkfilm.svg"

cp "$ROOT/README.md" "$STAGE/usr/share/doc/nkfilm/README.md"
cat > "$STAGE/usr/share/doc/nkfilm/copyright" <<'EOF'
nkfilm - local software for the Nikon LS-4000 ED. No upstream licence.
EOF

dpkg-deb --root-owner-group --build "$STAGE" "$ROOT/build/${PKG}_${VERSION}_${ARCH}.deb"
echo "built $ROOT/build/${PKG}_${VERSION}_${ARCH}.deb"

if [ "${1:-}" = "--install" ]; then
    sudo -n apt-get install -y "$ROOT/build/${PKG}_${VERSION}_${ARCH}.deb"
fi
