# Third-party software in Suntagma

Suntagma's own code is free software under the GNU Affero General Public License, version 3 or (at your option) any
later version: see [LICENSE](LICENSE). Its source code is at <https://github.com/travelingancientphilosopher/suntagma>.

The repository and the built app also contain, or bring along, the works below. Each keeps its own license.

## In this repository

| What | Where | License |
|---|---|---|
| Docxodus (Word document comparison, as WebAssembly) and the .NET runtime it runs on | `engine/docxodus/` | MIT, see `engine/docxodus/LICENSE` |
| Citation styles (Chicago, APA, MLA, Harvard Cite Them Right, Cambridge, Springer) from the CSL project | `engine/csl/`, `engine/style-default/*.csl` | Creative Commons Attribution-ShareAlike 3.0; authors and license are named inside each file |
| English spelling dictionaries (Hunspell) | `engine/style-default/vale/styles/config/dictionaries/` | en_GB: GNU LGPL; en_US: the SCOWL license (permissive); credits inside the files |

## In the built desktop app (Mac, Windows, Linux)

`packaging/fetch_runtime.py` puts these into the app when it is built. It also writes `licenses/` into the app, with each
program's own license text and a `SOURCES.txt` naming the exact versions and where their source code is.

| What | License | Source code |
|---|---|---|
| Pandoc | GNU GPL, version 2 or later | <https://github.com/jgm/pandoc> (the release with the version in `SOURCES.txt`) |
| GNU make | GNU GPL, version 3 or later | <https://ftp.gnu.org/gnu/make/> |
| Typst | Apache License 2.0 | <https://github.com/typst/typst> |
| CPython (python-build-standalone) | Python Software Foundation License, plus the licenses of the libraries it is built with (listed in its `LICENSE.txt`) | <https://github.com/astral-sh/python-build-standalone>, <https://www.python.org/downloads/source/> |
| PyMuPDF and MuPDF | GNU AGPL, version 3 | <https://github.com/pymupdf/PyMuPDF> |
| lxml | BSD | <https://github.com/lxml/lxml> |
| PyYAML | MIT | <https://github.com/yaml/pyyaml> |
| bibtexparser | MIT | <https://github.com/sciunto-org/python-bibtexparser> |
| Tauri and the Rust libraries compiled into the app's window | MIT or Apache 2.0 (each crate's own; see `desktop/src-tauri/Cargo.lock`) | <https://github.com/tauri-apps/tauri> |

Not included, but used when installed: LaTeX (TeX Live or TinyTeX), LibreOffice, Vale, LanguageTool, Git.

## In the server image (the web version)

`deploy/Dockerfile` puts these into the Docker image. `/app/licenses/SOURCES.txt` in the image, written when it is built,
names every program in it with its exact version and where its source code is. Each release has the same list attached.

| What | License | Source code |
|---|---|---|
| Debian and its packages, among them Git, GNU make, TeX Live, latexmk and the fonts | each its own, many under the GNU GPL: `/usr/share/doc/<package>/copyright` in the image | <https://snapshot.debian.org>, which keeps every version |
| Pandoc | GNU GPL, version 2 or later | <https://github.com/jgm/pandoc> |
| Typst | Apache License 2.0 | <https://github.com/typst/typst> |
| CPython | Python Software Foundation License | <https://www.python.org/downloads/source/> |
| PyMuPDF and MuPDF, lxml, PyYAML, bibtexparser | as in the table above | as in the table above |

`docker-compose.yml` also downloads Caddy (Apache License 2.0), from its makers.

## Offering the built app for download

Pandoc and GNU make are under the GPL. A download of the built app (a GitHub release, for instance) should:

1. keep the `licenses/` folder inside the app (the build does this), so that the license texts and exact versions go
   along with the programs;
2. offer the source code of those exact versions next to the download. The release workflow
   (`.github/workflows/desktop.yml`) attaches the source archives of pandoc and GNU make to every release for this;
   For the server image, `.github/workflows/server-image.yml` attaches the list of sources and pandoc's source archive;
   for Debian's packages the list points to Debian's own archive;
3. point to this repository for Suntagma's own source, which also satisfies the AGPL for the web version (the app links
   to it in Help).
