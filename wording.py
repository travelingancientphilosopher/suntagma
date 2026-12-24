"""wording.py --- words on screen that depend on where the app runs: the Mac app, Windows, Linux, or the web version.

The pages are written for the Mac ("Show in Finder", "on this Mac"). `fix(html)` rewrites those phrases on every page the
server sends (server.Handler._send) when the app runs elsewhere: Windows and Linux name their own file manager and say
"this computer"; the web version (webmode.py sets VE_WEB=1) has no folder to show, and keeps the projects on the server.
Only these exact phrases change, so a chapter's own text is not touched in practice. Tests: tests/test_wording.py.
"""
from __future__ import annotations

import os
import sys

# The app's name. Every page, window title and commit message the server makes takes it from here. To rename the app, also
# change what is built without Python: tauri.conf.json (productName, identifier), Cargo.toml and main.rs (APP, APP_ID), and
# the names in packaging/, make_app.sh, launch.sh and deploy/. NOT to be renamed: ~/.config/volume-editor (settings, venv and
# the engine link every project's Makefile names) and the "volume-editor" answer of /api/ping.
APP = "Suntagma"
# who the first commit of a new project is by (people.py leaves these out); the second is from when it was "Volume Editor"
APP_EMAILS = ("suntagma@localhost", "volume-editor@localhost")
# where the app's source code is (AGPL-3.0-or-later): Help links to it, which the license asks of the web version
SOURCE_URL = "https://github.com/travelingancientphilosopher/suntagma"
LICENSE_LINE = ("{app} is free software under the GNU Affero General Public License, version 3 or later. "
                "<a href='{url}' target=_blank>Source code</a> · it also carries Pandoc, Typst and other programs under their own licenses "
                "(THIRD-PARTY-NOTICES.md in the source).")


def license_html() -> str:
    return "<p class=by>" + LICENSE_LINE.format(app=APP, url=SOURCE_URL) + "</p>"


def where() -> str:
    """'web', 'mac', 'windows' or 'linux'."""
    if os.environ.get("VE_WEB") == "1":
        return "web"
    if sys.platform == "darwin":
        return "mac"
    return "windows" if sys.platform.startswith("win") else "linux"


def computer(place: str | None = None) -> str:
    """'this Mac', 'this computer', or (web) 'the server'."""
    place = place or where()
    return {"mac": "this Mac", "web": "the server"}.get(place, "this computer")


def file_manager(place: str | None = None) -> str:
    place = place or where()
    return {"mac": "Finder", "windows": "File Explorer", "linux": "the file manager"}.get(place, "")


# longest first: a phrase is replaced before the shorter ones inside it
_DESKTOP = [
    ("your Mac’s Keychain", "{keyring}"),
    ("Show in Finder", "{show}"),
    ("Reveal in Finder", "{show}"),
    ("shown in Finder", "{shown}"),
    ("the Mac's Open dialog", "the Open dialog"),
    ("Only on this Mac", "Only on this computer"),
    ("on this Mac", "on this computer"),
    ("this Mac", "this computer"),
]
_WEB = [
    ("your Mac’s Keychain", "your account on the server"),
    ("Show in Finder", "Download"),
    ("Reveal in Finder", "Download"),
    ("shown in Finder", "downloaded"),
    ("Only on this Mac", "Not shared yet"),
    ("Recommended. Works offline, on this Mac only, until you share it in the next step.",
     "Recommended. Every version is kept with the project; Download .zip or sharing keeps it beyond the server."),
    ("Works offline", "Works without sharing"),
    ("kept on this Mac, outside the cloud folder", "kept with the project"),
    ("is kept on this computer only", "is kept for your account only"),
    ("What you type is saved at once, on this computer.", "What you type is saved at once, in your copy on the server."),
    ("Your changes stay on this computer until you press Sync.",
     "Your changes stay in your copy on the server until you press Sync (or Download .zip)."),
    ("Only on this computer: there is no shared copy yet.", "Only in your copy on the server: there is no shared copy yet."),
    ("everything works on this computer", "everything works in your copy on the server"),
    ("saves a version on this computer", "saves a version in your copy on the server"),
    ("It stays on this computer until you connect a shared copy.", "It stays in your copy on the server until you connect a shared copy."),
    ("on this Mac", "on the server"),
    ("on this computer", "on the server"),
    ("this Mac", "the server"),
    ("this computer", "the server"),
]


def pairs(place: str | None = None) -> list[tuple[str, str]]:
    place = place or where()
    if place == "mac":
        return []
    if place == "web":
        return _WEB
    show = "Show in File Explorer" if place == "windows" else "Show in folder"
    shown = "shown in File Explorer" if place == "windows" else "shown in its folder"
    keyring = "Windows Credential Manager" if place == "windows" else "your system’s keyring"
    return [(a, b.format(show=show, shown=shown, keyring=keyring)) for a, b in _DESKTOP]


_CACHE: dict[str, list[tuple[bytes, bytes]]] = {}


def fix(body: bytes, place: str | None = None) -> bytes:
    place = place or where()
    if place == "mac":
        return body
    pp = _CACHE.get(place)
    if pp is None:
        pp = _CACHE[place] = [(a.encode("utf-8"), b.encode("utf-8")) for a, b in pairs(place)]
    for a, b in pp:
        if a in body:
            body = body.replace(a, b)
    return body


def fix_text(s: str, place: str | None = None) -> str:
    return fix(s.encode("utf-8"), place).decode("utf-8")
