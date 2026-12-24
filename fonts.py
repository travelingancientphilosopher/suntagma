"""fonts.py --- the fonts installed on this computer, for the font fields of the Layout screen.

families() -> {"all": [...], "greek": [...]}: every family, and those with the letters of polytonic Greek. On a Mac the system is
asked (through osascript), elsewhere fontconfig (fc-list). Both lists are empty when neither answers. Read once per run of the app.
"""
from __future__ import annotations

import json
import subprocess
import sys

_JXA = """ObjC.import('AppKit');const m=$.NSFontManager.sharedFontManager,fs=ObjC.deepUnwrap(m.availableFontFamilies),g=[];
fs.forEach(f=>{const x=m.fontWithFamilyTraitsWeightSize($(f),0,5,12);if(!x.isNil()&&x.coveredCharacterSet.longCharacterIsMember(0x1F00))g.push(f)});
JSON.stringify({all:fs,greek:g})"""
_seen: dict = {}


def _run(cmd: list[str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def _tidy(names) -> list[str]:
    return sorted({n.strip() for n in names if n.strip() and not n.strip().startswith(".")}, key=str.casefold)


def families() -> dict:
    if _seen:
        return _seen
    got = {}
    if sys.platform == "darwin":
        try:
            got = json.loads(_run(["osascript", "-l", "JavaScript", "-e", _JXA]) or "{}")
        except ValueError:
            got = {}
    if not got.get("all"):
        first = lambda t: [ln.split(",")[0].replace("\\-", "-") for ln in t.splitlines()]  # noqa: E731
        got = {"all": first(_run(["fc-list", ":", "family"])), "greek": first(_run(["fc-list", ":charset=1f00", "family"]))}
    out = {"all": _tidy(got.get("all") or []), "greek": _tidy(got.get("greek") or [])}
    if out["all"]:
        _seen.update(out)
    return out
