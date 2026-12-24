#!/bin/bash
# make_app.sh --- build "Suntagma.app", a double-clickable launcher, on this Mac.
#
#     bash make_app.sh                     # puts Suntagma.app in ~/Applications
#     bash make_app.sh /some/folder        # ... or wherever you like
#
# The app is a thin launcher that points at THIS folder (the volume-editor checkout), so `git pull` here updates it;
# build it again only if you move the folder. It is not code-signed: it was made on this computer, so it
# opens normally here. On another Mac (if you copy the .app over) macOS asks once: right-click the app, choose
# Open, confirm.
set -e
APPDIR="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/Applications}"
APP="$DEST/Suntagma.app"
mkdir -p "$DEST"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/MacOS/Suntagma" <<SH
#!/bin/bash
APPDIR="$APPDIR"
exec "\$APPDIR/launch.sh" "\$@"
SH
chmod +x "$APP/Contents/MacOS/Suntagma" "$APPDIR/launch.sh" "$APPDIR/Suntagma.command" 2>/dev/null || true

cat > "$APP/Contents/Info.plist" <<'PL'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Suntagma</string>
  <key>CFBundleDisplayName</key><string>Suntagma</string>
  <key>CFBundleIdentifier</key><string>local.suntagma</string>
  <key>CFBundleExecutable</key><string>Suntagma</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleShortVersionString</key><string>0.2</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PL

# an icon, if this Mac has the tools (sips + iconutil ship with macOS)
if command -v iconutil >/dev/null 2>&1; then
  TMP="$(mktemp -d)"
  if python3 "$APPDIR/make_icon.py" "$TMP/icon.png" >/dev/null 2>&1; then
    mkdir "$TMP/AppIcon.iconset"
    for s in 16 32 128 256 512; do
      sips -z $s $s "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
      sips -z $((s*2)) $((s*2)) "$TMP/icon.png" --out "$TMP/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
    done
    iconutil -c icns "$TMP/AppIcon.iconset" -o "$APP/Contents/Resources/AppIcon.icns" 2>/dev/null || true
  fi
  rm -rf "$TMP"
fi
touch "$APP"
echo "built: $APP"
echo "Open it by double-clicking; drag it to the Dock if you like."
