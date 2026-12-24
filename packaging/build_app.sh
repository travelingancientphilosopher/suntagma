#!/bin/bash
# build_app.sh --- build the self-contained "Suntagma.app" (and, with --dmg, a disk image) ON A MAC.
#
#     bash packaging/build_app.sh                 # -> ~/Applications/Suntagma.app   (for this Mac's chip)
#     bash packaging/build_app.sh --dmg           # ... and dist/Suntagma-<version>-<arch>.dmg (in this repository)
#     ARCH=x86_64 bash packaging/build_app.sh     # build for Intel Macs (on an Apple-silicon Mac, needs Rosetta for the smoke test)
#
# What goes into the app (Contents/Resources/):
#     python/   a relocatable CPython (astral-sh/python-build-standalone) with the packages of packaging/requirements.txt
#     bin/      pandoc 3 (the official macOS build)
#     app/      this repository's code (no tests)
# Nothing outside the .app is needed to run it, except Git (macOS offers to install it) and, for PDF output only, TinyTeX
# (the app's Setup page installs it). The download addresses are looked up on GitHub when you build, so the newest
# builds are used; pin them with PYTHON_URL=... and PANDOC_URL=... if you want a reproducible build.
#
# Signing: by default the app is signed "ad hoc" (enough to run on this Mac; on another Mac the first start needs
# right-click > Open). With a paid Apple Developer ID:
#     CODESIGN_ID="Developer ID Application: Your Name (TEAMID)" NOTARY_PROFILE=my-notary bash packaging/build_app.sh --dmg
# (NOTARY_PROFILE is a keychain profile made with `xcrun notarytool store-credentials`.)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
ARCH="${ARCH:-$(uname -m)}"
PYVER="${PYVER:-3.12}"
# The app is assembled and signed in a temporary folder OUTSIDE iCloud/Dropbox-synced places (sync clients add hidden
# file attributes that make `codesign` refuse the bundle), then copied to OUT with those attributes left out.
OUT="${OUT:-$HOME/Applications}"
DMGDIR="${DMGDIR:-$REPO/dist}"
WORK="${WORK:-${TMPDIR:-/tmp}/suntagma-build-$ARCH}"
CACHE="${CACHE:-$HOME/Library/Caches/suntagma-build}"
VERSION="$(tr -d '[:space:]' < "$REPO/VERSION")"
DMG=0; [ "${1:-}" = "--dmg" ] && DMG=1

case "$ARCH" in
  arm64|aarch64) TRIPLE="aarch64-apple-darwin"; PANDOC_ARCH="arm64" ;;
  x86_64)        TRIPLE="x86_64-apple-darwin";  PANDOC_ARCH="x86_64" ;;
  *) echo "unknown ARCH $ARCH"; exit 1 ;;
esac
[ "$(uname)" = "Darwin" ] || { echo "This script builds a macOS app and has to run on a Mac."; exit 1; }
command -v curl >/dev/null && command -v python3 >/dev/null || { echo "curl and python3 are needed (python3: run xcode-select --install)"; exit 1; }

say() { printf '\n==> %s\n' "$*"; }
# newest release asset whose name matches a regex:  gh_asset OWNER/REPO REGEX
gh_asset() {
  # (macOS ships bash 3.2: no empty-array expansion under `set -u`, so the optional header is done with ${var:+...})
  curl -fsSL ${GITHUB_TOKEN:+-H} ${GITHUB_TOKEN:+"Authorization: Bearer $GITHUB_TOKEN"} "https://api.github.com/repos/$1/releases/latest" | python3 -c '
import json, re, sys
rx = re.compile(sys.argv[1]); d = json.load(sys.stdin)
for a in d["assets"]:
    if rx.search(a["name"]):
        print(a["browser_download_url"]); break
else:
    sys.exit("no release file matches " + sys.argv[1])' "$2"
}

mkdir -p "$WORK" "$CACHE"
APP="$WORK/Suntagma.app"
RES="$APP/Contents/Resources"

say "Python ($PYVER, $TRIPLE)"
PYTHON_URL="${PYTHON_URL:-$(gh_asset astral-sh/python-build-standalone "^cpython-${PYVER//./\\.}\\.[0-9]+\\+[0-9]+-${TRIPLE}-install_only\\.tar\\.gz\$")}"
echo "$PYTHON_URL"
PYTAR="$CACHE/$(basename "$PYTHON_URL")"
[ -f "$PYTAR" ] || curl -fL --progress-bar -o "$PYTAR" "$PYTHON_URL"

say "pandoc ($PANDOC_ARCH)"
PANDOC_URL="${PANDOC_URL:-$(gh_asset jgm/pandoc "^pandoc-[0-9.]+-${PANDOC_ARCH}-macOS\\.zip\$")}"
echo "$PANDOC_URL"
PDZIP="$CACHE/$(basename "$PANDOC_URL")"
[ -f "$PDZIP" ] || curl -fL --progress-bar -o "$PDZIP" "$PANDOC_URL"

say "Assembling $APP"
rm -rf "$APP" "$WORK/py" "$WORK/pd"
mkdir -p "$APP/Contents/MacOS" "$RES/bin" "$RES/app" "$WORK/py" "$WORK/pd"
tar -xzf "$PYTAR" -C "$WORK/py"
mv "$WORK/py/python" "$RES/python"
unzip -q "$PDZIP" -d "$WORK/pd"
cp "$(find "$WORK/pd" -type f -name pandoc -perm -u+x | head -1)" "$RES/bin/pandoc"
chmod +x "$RES/bin/pandoc"

say "Python packages"
"$RES/python/bin/python3" -m pip install --quiet --no-warn-script-location --disable-pip-version-check -r "$HERE/requirements.txt"

say "The app's own code"
( cd "$REPO" && cp *.py *.js *.lua *.sh VERSION "$RES/app/" )
chmod +x "$RES/app/launch.sh"
find "$RES" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$RES/python" -type d \( -name test -o -name tests -o -name idle_test \) -prune -exec rm -rf {} + 2>/dev/null || true

NATIVE=0
if [ "${NATIVE_LAUNCHER:-1}" = 1 ] && command -v swiftc >/dev/null 2>&1; then
  say "Native launcher (own window, Open Folder, Dock drop)"
  if swiftc -O -target "$ARCH-apple-macos12.0" "$HERE/launcher/main.swift" -framework Cocoa -framework WebKit \
        -o "$APP/Contents/MacOS/Suntagma" 2>"$WORK/swiftc.log"; then
    NATIVE=1; echo "compiled"
  else
    echo "swiftc failed, so the plain shell launcher is used instead (the app still works). First lines of $WORK/swiftc.log:"
    head -20 "$WORK/swiftc.log"
  fi
elif [ "${NATIVE_LAUNCHER:-1}" = 1 ]; then
  echo "No swiftc (install the Xcode command line tools with: xcode-select --install) --- using the plain shell launcher."
fi
if [ "$NATIVE" = 0 ]; then
cat > "$APP/Contents/MacOS/Suntagma" <<'SH'
#!/bin/bash
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
export VOLUME_BUNDLED=1
export VOLUME_PYTHON="$RES/python/bin/python3"
export PATH="$RES/bin:$PATH"
exec "$RES/app/launch.sh" "$@"
SH
fi
chmod +x "$APP/Contents/MacOS/Suntagma"
DOCTYPES=""
if [ "$NATIVE" = 1 ]; then
  DOCTYPES='<key>CFBundleDocumentTypes</key><array><dict><key>CFBundleTypeName</key><string>Folder</string><key>CFBundleTypeRole</key><string>Viewer</string><key>LSItemContentTypes</key><array><string>public.folder</string></array></dict></array>'
fi

cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Suntagma</string>
  <key>CFBundleDisplayName</key><string>Suntagma</string>
  <key>CFBundleIdentifier</key><string>info.jonathangreig.suntagma.classic</string>
  <key>CFBundleExecutable</key><string>Suntagma</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>$([ "$NATIVE" = 1 ] && echo 12.0 || echo 11.0)</string>
  $DOCTYPES
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PL

if command -v iconutil >/dev/null 2>&1 && python3 "$REPO/make_icon.py" "$WORK/icon.png" >/dev/null 2>&1; then
  rm -rf "$WORK/AppIcon.iconset"; mkdir "$WORK/AppIcon.iconset"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$WORK/icon.png" --out "$WORK/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$WORK/icon.png" --out "$WORK/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$WORK/AppIcon.iconset" -o "$RES/AppIcon.icns" || true
fi

say "Checking what was built"
"$RES/bin/pandoc" --version | head -1
"$RES/python/bin/python3" -c "import sys, yaml, lxml, bibtexparser, pymupdf, webview; print('python', sys.version.split()[0], '- yaml, lxml, bibtexparser, pymupdf, pywebview import fine')"
"$RES/python/bin/python3" "$RES/app/volume.py" --help >/dev/null && echo "volume.py starts"

say "Signing"
xattr -cr "$APP" 2>/dev/null || true
if [ -n "${CODESIGN_ID:-}" ]; then
  codesign --force --deep --timestamp --options runtime --entitlements "$HERE/entitlements.plist" --sign "$CODESIGN_ID" "$APP"
else
  codesign --force --deep --sign - "$APP"
fi
codesign --verify --deep "$APP" && echo "signature ok"

say "Copying to $OUT"
mkdir -p "$OUT"
FINAL="$OUT/Suntagma.app"
rm -rf "$FINAL"
ditto --noextattr --norsrc "$APP" "$FINAL"
codesign --verify --deep "$FINAL" && echo "signature still ok after the copy"

if [ "$DMG" = 1 ]; then
  say "Disk image"
  STAGE="$WORK/dmg"; rm -rf "$STAGE"; mkdir -p "$STAGE" "$DMGDIR"
  ditto --noextattr --norsrc "$APP" "$STAGE/Suntagma.app"; ln -s /Applications "$STAGE/Applications"
  DMGFILE="$DMGDIR/Suntagma-$VERSION-$ARCH.dmg"; rm -f "$DMGFILE"
  hdiutil create -volname "Suntagma" -srcfolder "$STAGE" -ov -format UDZO "$DMGFILE" >/dev/null
  if [ -n "${CODESIGN_ID:-}" ]; then
    codesign --force --timestamp --sign "$CODESIGN_ID" "$DMGFILE"
    if [ -n "${NOTARY_PROFILE:-}" ]; then
      xcrun notarytool submit "$DMGFILE" --keychain-profile "$NOTARY_PROFILE" --wait
      xcrun stapler staple "$DMGFILE"
    fi
  fi
  echo "built: $DMGFILE"
fi
say "Done: $FINAL  ($(du -sh "$FINAL" | cut -f1))"
echo "Open it by double-clicking. On first launch it asks for nothing: the Setup page shows what else is useful (Git, TinyTeX, Vale)."
