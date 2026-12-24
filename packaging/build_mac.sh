#!/bin/bash
# build_mac.sh --- Suntagma for other people's Macs: the app and a disk image with everything inside.
#
#     bash packaging/build_mac.sh            # for this Mac's kind of chip
#     bash packaging/build_mac.sh --fresh    # download Python, pandoc, Typst and make again first
#
# `cargo tauri build` alone still makes the small app that uses the Python and pandoc of this Mac. This script first puts
# a Python with its packages, pandoc, Typst and make into desktop/runtime/ (packaging/fetch_runtime.py; kept for the next
# build), then builds with tauri.release.conf.json, which packs them. Not inside: Git (macOS offers to install it) and
# LaTeX (Setup installs TinyTeX when wanted).
#
# Signing: "-" in tauri.release.conf.json signs for no one in particular, which macOS needs to start the app at all. On
# another Mac the first start is refused once: System Settings > Privacy & Security > Open Anyway. With a paid Apple
# Developer ID, set APPLE_SIGNING_IDENTITY (and APPLE_ID, APPLE_PASSWORD, APPLE_TEAM_ID to notarize).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
RUN="$REPO/desktop/runtime"
[ "$(uname)" = Darwin ] || { echo "This builds the Mac app and has to run on a Mac."; exit 1; }
command -v cargo >/dev/null || { [ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"; }
command -v cargo >/dev/null || { echo "Rust is missing: see desktop/README.md"; exit 1; }

if [ "${1:-}" = --fresh ] || [ ! -f "$RUN/ready" ]; then
  python3 "$HERE/fetch_runtime.py"
  touch "$RUN/ready"
fi
cd "$REPO/desktop/src-tauri"
cargo tauri build --bundles app --config tauri.release.conf.json

APP="$REPO/desktop/src-tauri/target/release/bundle/macos/Suntagma.app"
R="$APP/Contents/Resources"
echo; echo "Checking what was built (as on a Mac with nothing installed)"
clean() { env -i HOME="$(mktemp -d)" LANG=en_US.UTF-8 PYTHONDONTWRITEBYTECODE=1 PATH="$R/bin:/usr/bin:/bin" "$@"; }
clean "$R/python/bin/python3" -c "import yaml, lxml.etree, bibtexparser, pymupdf; print('Python and its packages: fine')"
clean "$R/python/bin/python3" "$R/app/volume.py" --help >/dev/null; echo "The app's own code: fine"
for p in pandoc typst make; do clean "$R/bin/$p" --version | head -1; done
codesign --verify "$APP" && echo "Signature: fine"

echo; echo "Disk image"
VERSION="$(sed -n 's/.*"version": "\(.*\)".*/\1/p' tauri.conf.json | head -1)"
DMG="$REPO/dist/Suntagma-$VERSION-$(uname -m).dmg"
STAGE="$(mktemp -d)"; mkdir -p "$REPO/dist"; rm -f "$DMG"
ditto "$APP" "$STAGE/Suntagma.app"; ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -volname "Suntagma" -srcfolder "$STAGE" -format UDZO "$DMG"
rm -rf "$STAGE"
echo
echo "The app:        $APP  ($(du -sh "$APP" | cut -f1))"
echo "To give others: $DMG  ($(du -sh "$DMG" | cut -f1))"
