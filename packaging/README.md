# Packaging

Everything for turning this folder into something you can double-click or `brew install`.

| File | What it does |
|---|---|
| `build_mac.sh` | **The one to use:** the desktop app (Tauri) for anyone's Mac, with Python, pandoc, Typst and make inside. See `desktop/README.md`. |
| `fetch_runtime.py` | Downloads what the desktop app carries (Mac, Windows, Linux). |
| `build_app.sh` | The older app without Tauri. Builds `~/Applications/Suntagma.app` (and with `--dmg` a disk image in `dist/`). Run it **on a Mac**. |
| `requirements.txt` | Python packages put inside the app. |
| `entitlements.plist` | Only used when signing with an Apple Developer ID. |
| `homebrew/suntagma.rb` | Draft formula: `brew install` for people who prefer the command line. |
| `homebrew/suntagma-cask.rb` | Draft cask: `brew install --cask` for the signed `.app`. |

## Build the app

```
bash packaging/build_app.sh          # about 5 minutes the first time (downloads about 150 MB)
open ~/Applications
```

The app contains its own Python, pandoc 3 and the Python packages, so a Mac with nothing installed can run it. Not inside the
app, by design: **Git** (macOS offers to install it) and, for PDF output only, **TinyTeX** (Setup page → Install).
Vale and LanguageTool are optional (Setup page → Install, needs Homebrew).

The app is signed ad hoc. It opens without fuss on the Mac that built it; on another Mac the first start needs
System Settings > Privacy & Security > Open Anyway (on macOS 14 or earlier, right-click → Open). For no warning at all you need a paid Apple Developer ID; see the comments in `build_app.sh`
(`CODESIGN_ID`, `NOTARY_PROFILE`).

## Versions and updates

The version is the one line in `VERSION`. The app checks for a newer one once a day (Setup → Updates):
- an app folder that is a Git checkout with a remote: `git fetch`, then **Update now** does `git pull --ff-only`;
- the double-click app: set `"update_url"` in `~/.config/suntagma/config.json` to a GitHub "latest release" address
  (`https://api.github.com/repos/OWNER/REPO/releases/latest`) or to a small JSON file `{"version": "0.2.0", "url": "...", "notes": "..."}`.

To release: change `VERSION`, build the `.dmg` for both chips (`ARCH=x86_64 ...` for Intel), attach them to a GitHub release
tagged `v<version>`.


## The native launcher (`launcher/main.swift`)

When `swiftc` is available (Xcode command line tools: `xcode-select --install`), `build_app.sh` compiles `launcher/main.swift`
into the app's executable. It starts the Python server inside the app and shows the editor in its own window (WKWebView),
so there is one Dock icon and no Python icon. It also adds:

- **File > Open Folder...** (and dropping a folder on the Dock icon): opens another volume or paper, registers it in the list
  (`~/.config/suntagma/config.json`) and makes it current. The same list is behind **Volumes** in the sidebar menu.
- native handling of confirm boxes, file pickers (Import) and downloads (Export saves to Downloads and shows the file in Finder)
- the server stops when the window closes; the Quit button inside the editor closes the app.

If `swiftc` is missing or the compile fails, the build says so and falls back to the plain shell launcher (the app then opens
through `launch.sh`: in its own window if pywebview is present, otherwise in the browser). `NATIVE_LAUNCHER=0 bash packaging/build_app.sh`
forces the shell launcher. Minimum macOS is 12 with the native launcher, 11 without.

## Several volumes

Each volume is a self-contained folder (chapters, bib, project.yaml, scripts/, style/). *Volumes* offers to open any folder, start a
new empty volume that copies scripts/ and style/ from one you have (its word list starts empty), or add the tools to a folder
that lacks them. From a terminal: `python3 volume.py app --open FOLDER`.
