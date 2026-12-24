# The desktop app (Tauri v2)

The window around the app. `server.py` and its pages stay as they are; this starts the server on a free local port,
opens **one window per volume or paper**, and gives the Mac its **native menus** (File, Edit, View with the four modes
⌘1–⌘4, To Do ⌘T, Go to ⌘K, Window, Help). A menu item opens a page in the front window, or calls the hook the
workspace page offers (`window.__menu`, in `shell.py`). Quitting stops the server.

Build (needs Rust: `curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh`, then `cargo install tauri-cli --version "^2"`):

    cd desktop/src-tauri
    cargo tauri dev                 # a window on the working copy (uses ~/.config/volume-editor/python)
    cargo tauri build               # the small app, for this Mac only: it uses the Python and pandoc installed here
    bash packaging/build_mac.sh     # (from the repository's top) the app for anyone's Mac, with everything inside

`build_mac.sh` first fetches a Python with its packages, pandoc, Typst and make into `desktop/runtime/`
(`packaging/fetch_runtime.py`; about 150 MB, kept for the next build, `--fresh` fetches again) and builds with
`tauri.release.conf.json`, which packs them into Resources/`python` and `bin`. The app prefers those to whatever the Mac
has. It makes the app (`src-tauri/target/release/bundle/macos/`) and a disk image for
others (`dist/`), for the chip of the Mac it runs on.

Not packed: **Git** (macOS offers to install it the first time) and **LaTeX**, which only the PDFs of facing translations and
whole volumes need: Layout and Setup offer to install TinyTeX (about 300 MB) when it is missing.
Another one-file program to pack is one line in `EXTRA` in `fetch_runtime.py`.

Not signed with a paid Apple certificate: on another Mac the first start is refused once, then
System Settings > Privacy & Security > Open Anyway.

Quitting (⌘Q is our own menu item) and closing a window first call the page's `window.__flush()`, wait for
`/desktop/flushed`, and keep the window open when the last words could not be saved; asking again within ten seconds quits.
The server gets SIGTERM and finishes a save under way.

Status (3 Dec 2026): builds and runs. `cargo tauri build --bundles app` (tauri-cli 2.13) makes `src-tauri/target/release/bundle/macos/Suntagma.app` (about 10 MB), which starts the bundled server with the venv Python.

## Windows and Linux

The same code builds for Windows and Linux; a Mac cannot build them, so GitHub Actions does
(`.github/workflows/desktop.yml`: Actions tab, "Desktop builds", Run workflow; or push a tag `v<version>`).
It makes a Windows installer (`…_x64-setup.exe`, per user, no administrator) and a Linux `.deb` and `.AppImage`.

Each carries its own Python with the packages, pandoc, Typst and GNU make: `packaging/fetch_runtime.py` puts them in
`desktop/runtime/` (not in Git), and `tauri.windows.conf.json` / `tauri.linux.conf.json` add that folder to the bundle.
The Mac's equivalent is `tauri.release.conf.json`, named by `packaging/build_mac.sh`.

Differences from the Mac:
- the window keeps the system's title bar, and the menus sit in each window (pages see `window.__desktopOS`:
  `"mac"`, `"windows"` or `"linux"`);
- Windows needs **Git for Windows** installed: the app uses its `bash` and coreutils for the build pipeline (the
  Makefile is written for bash), and its Credential Manager for GitHub sign-in;
- the engine link `~/.config/volume-editor/engine` is a directory junction on Windows (a symbolic link would need
  Developer Mode);
- not signed: Windows SmartScreen asks once (More info, Run anyway); the AppImage needs `chmod +x`.
- Not yet done off the Mac: the Setup page's TinyTeX and Vale installers, and the server's own folder picker
  (`osascript`; the desktop window uses its own dialog instead).
