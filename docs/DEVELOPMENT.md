# Developing Suntagma

How to run, test and build the app, and where to look in the code. For what the app does, see the [README](../README.md) or Help in the app.

## How it is put together

- **The app** is a local web server in Python (`server.py`, standard library only) with plain JavaScript in the browser. It listens on this computer only.
- **The engine** (`engine/`) holds the build tools: a Makefile, Python scripts and Pandoc filters. They make the Word files and PDFs and read returned Word files. See [engine/README.md](../engine/README.md).
- **The desktop window** (`desktop/`) is a Tauri app that starts the server and shows it in native windows. See [desktop/README.md](../desktop/README.md).
- **The web version** (`deploy/`, `webmode.py`) adds accounts and temporary project copies. See [deploy/README.md](../deploy/README.md).

[CLAUDE.md](../CLAUDE.md) has the detailed working notes: how each part behaves, and why.

The app was once called Volume Editor. Its settings are in `~/.config/suntagma`. If you have used it under the old name, the app moves the old settings folder there and leaves a link at `~/.config/volume-editor`, because older projects refer to it. Keep that link.

## Run from source

You need Python 3.10 or later, Git, GNU make and Pandoc 3. PDFs of papers and chapters use Typst. Facing translations and whole volumes use XeLaTeX.

```bash
./launch.sh                        # Mac: sets up the Python packages once, then opens the app
python3 volume.py app              # opens http://127.0.0.1:8765 in the browser
python3 volume.py app --open DIR   # the same, with the project in DIR
```

`launch.sh` keeps its Python packages in `~/.config/suntagma/venv`. On Linux use the second command, after `pip install -r packaging/requirements.txt` in a virtual environment: `launch.sh` tries to open a window there, which fails without GTK or Qt.

## On the command line

```bash
python3 volume.py doctor           # what is installed and what is missing
python3 volume.py init             # copy in a project from its Git address
python3 volume.py status           # your changes, and who changed each chapter last
python3 volume.py sync -m "note"   # save a version, bring in others' changes, send yours
python3 volume.py sync --abort     # give up a sync that stopped on a conflict
```

Inside a project, `make` lists the build commands for its type.

## Tests

```bash
python3 -m unittest discover -s tests
```

The tests make their own small projects in temporary folders. Those that need Pandoc 3, Node or a full volume are skipped when it is missing. To include the last group, set `VOLUME_REPO` to the folder of a volume that has its own `scripts/`.

Use invented names and titles in tests, samples and screenshots.

## Where things are

| Files | What they do |
|---|---|
| `server.py`, `shell.py`, `ui.js` | Routes, the main window with its sidebar, shared page behavior |
| `reader.py`, `writer.py`, `richedit.js`, `mdedit.js` | Reading, editing, and the Markdown view |
| `facing.py`, `commentary.py`, `sections.py` | Facing translations |
| `imports.py`, `reviewunits.py`, `engine/scripts/roundtrip/` | Returned Word files |
| `send.py`, `layout.py`, `exports.py`, `exportfmt.py` | Layout, export and sending |
| `bibpages.py`, `bibedit.js`, `bibtools.py`, `lookup.py`, `libraries.py` | References |
| `history.py`, `versions.py`, `undo.py`, `sync.py`, `conflicts.py` | Versions, undo, syncing, conflicts |
| `newproject.py`, `volumes.py`, `prefs.py`, `setup_pages.py` | New projects, project list, settings, setup |
| `helppages.py` | Help. Update its guide when a feature changes. |

## How the text is stored

- A comment is an HTML comment after its paragraph, tied to words in it: `<!-- REVIEW anchored to: "words" ... -->`.
- Suggestions are CriticMarkup: `{++added++}`, `{--deleted--}`, `{~~old~>new~~}`.
- Edits change as little of the file as possible. What the editor cannot show safely is left exactly as written.
- The app keeps the text from before each edit in the project's `build/undo/`, and earlier bibliographies in `build/bib-backups/`. Git ignores `build/`, and `make clean` deletes it.

## Build the desktop app

On a Mac, with Rust and the Tauri command line tool installed ([how](../desktop/README.md)):

```bash
bash packaging/build_mac.sh
```

This makes the app and a disk image in `dist/`, with Python, Pandoc, Typst and make inside. Git and LaTeX are not included.

Windows and Linux builds are made by `.github/workflows/desktop.yml`. Pushing a tag such as `v0.1.0` runs them and attaches the Linux files to a GitHub release. The Windows installer is only kept on the run's page for now, because the app does not work properly on Windows yet (dates and line endings). The Mac disk image has to be added by hand.

Before you offer a download, read the last section of [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md): some of the bundled programs require their source code to be offered with it.
