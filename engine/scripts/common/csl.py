#!/usr/bin/env python3
"""
csl.py --- which citation style (CSL file) the volume prints with.

The volume-wide choice is the `csl:` line of project.yaml (tracked in Git, so every editor builds the same output).
`apply` also writes it into the pandoc defaults files in style/defaults/ (pandoc reads the style from there), so
nothing else has to know about it. One export can still use another style: `make ... CSLFILE=style/other.csl`.

    python3 scripts/common/csl.py list                     # the styles in style/, which is current, and each one's class
    python3 scripts/common/csl.py current
    python3 scripts/common/csl.py apply style/chicago-author-date.csl
    python3 scripts/common/csl.py fetch apa                # add a style from the Zotero style repository (needs internet)
    python3 scripts/common/csl.py fetch apa --shelf        # ... to the app's styles, for every project (~/.config/suntagma/csl)
    python3 scripts/common/csl.py shelf                    # the styles every project can use (the app's and the ones added)

Only in-text styles (author-date, numeric, ...) work with the pipeline: the footnotes are written by hand, and
style/filters/footnote-citation-brackets.lua assumes citeproc renders in-text citations. Note-class styles are listed
but refused unless --force.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

from project import ROOT

STYLE = ROOT / "style"
PROJECT = ROOT / "project.yaml"
DEFAULT = "style/harvard-cite-them-right.csl"
DEFAULTS_DIR = STYLE / "defaults"
REPO = "https://raw.githubusercontent.com/citation-style-language/styles/master/{}.csl"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*$")


def info(path: Path) -> dict:
    t = path.read_text(encoding="utf-8", errors="replace")
    head = t[:6000]
    cls = re.search(r'<style\b[^>]*\bclass="([^"]+)"', head)
    title = re.search(r"<title>([^<]+)</title>", head)
    return {"file": f"style/{path.name}", "name": path.stem, "title": (title.group(1).strip() if title else path.stem),
            "class": cls.group(1) if cls else "?", "dependent": 'rel="independent-parent"' in head}


# Styles every project can use without fetching: the ones that come with the app (engine/csl/: author-date styles
# common in the humanities) and the ones added in the app's own settings (~/.config/suntagma/csl/). "Use this"
# copies one into the project's style/, so the project still builds on its own and for everyone who syncs it.
_SETTINGS = [Path.home() / ".config" / n for n in ("suntagma", "volume-editor")]      # the second: its name until December 2026
SHELVES = [Path(__file__).resolve().parents[2] / "csl", next((d for d in _SETTINGS if d.is_dir()), _SETTINGS[0]) / "csl"]


def shelf() -> list[Path]:
    seen, out = set(), []
    for d in reversed(SHELVES):                       # a style added in the settings wins over the app's own copy
        for p in sorted(d.glob("*.csl")) if d.is_dir() else []:
            if p.name not in seen:
                seen.add(p.name)
                out.append(p)
    return sorted(out, key=lambda p: p.name)


def available() -> list[dict]:
    own = [info(p) for p in sorted(STYLE.glob("*.csl"))]
    names = {Path(i["file"]).name for i in own}
    for p in shelf():
        if p.name not in names:
            i = info(p)
            own.append({**i, "file": "shelf:" + p.name, "shelf": True})
    return own


def current() -> str:
    if PROJECT.exists():
        m = re.search(r"^csl:\s*(\S+)", PROJECT.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1).strip("'\"")
    return DEFAULT


def apply(rel: str, force: bool = False) -> dict:
    if rel.startswith("shelf:"):                      # one of the app's styles: the project gets its own copy first
        src = next((p for p in shelf() if p.name == rel[6:]), None)
        if not src:
            return {"ok": False, "error": f"no style {rel[6:]} among the app's styles"}
        STYLE.mkdir(exist_ok=True)
        (STYLE / src.name).write_bytes(src.read_bytes())
        rel = f"style/{src.name}"
    p = (ROOT / rel).resolve()
    if p.parent != STYLE.resolve() or p.suffix != ".csl" or not p.exists():
        return {"ok": False, "error": f"{rel} is not a .csl file in style/"}
    i = info(p)
    if i["dependent"]:
        return {"ok": False, "error": "this is a dependent style (it only points to a parent style); fetch the parent instead"}
    if i["class"] != "in-text" and not force:
        return {"ok": False, "error": f"{i['title']} is a {i['class']} style; the pipeline needs an in-text style (see the note in csl.py)"}
    rel = f"style/{p.name}"
    t = PROJECT.read_text(encoding="utf-8") if PROJECT.exists() else ""
    if re.search(r"^csl:.*$", t, re.M):
        t = re.sub(r"^csl:.*$", f"csl: {rel}", t, count=1, flags=re.M)
    else:
        line = f"csl: {rel}                # citation style used by every export (chosen in the app, or edit here)\n"
        m = re.search(r"^style:.*\n", t, re.M)
        t = (t[:m.end()] + line + t[m.end():]) if m else (t.rstrip("\n") + "\n" + line)
    PROJECT.write_text(t, encoding="utf-8")
    changed = []
    for f in sorted(DEFAULTS_DIR.glob("*.yaml")):
        s = f.read_text(encoding="utf-8")
        n = re.sub(r"^csl:.*$", f"csl: {rel}", s, flags=re.M)
        if n != s:
            f.write_text(n, encoding="utf-8")
            changed.append(f.name)
    return {"ok": True, "csl": rel, "title": i["title"], "updated": changed}


def fetch(ident: str, to_shelf: bool = False) -> dict:
    ident = ident.strip().lower().removesuffix(".csl")
    if not ID_RE.match(ident):
        return {"ok": False, "error": "a style id looks like 'apa' or 'chicago-author-date'"}
    try:
        with urllib.request.urlopen(REPO.format(ident), timeout=30) as r:
            data = r.read()
    except Exception as e:
        return {"ok": False, "error": f"could not download '{ident}': {e}"}
    text = data.decode("utf-8", errors="replace")
    if "<style" not in text[:3000]:
        return {"ok": False, "error": "that is not a CSL file"}
    where = SHELVES[1] if to_shelf else STYLE        # the app's settings keep it for every project
    where.mkdir(parents=True, exist_ok=True)
    dest = where / f"{ident}.csl"
    dest.write_text(text, encoding="utf-8")
    i = info(dest)
    if i["dependent"]:
        dest.unlink()
        return {"ok": False, "error": f"'{ident}' is a dependent style (a journal variant of a parent); look for the parent style"}
    return {"ok": True, **i}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list"); sub.add_parser("current")
    s = sub.add_parser("apply"); s.add_argument("file"); s.add_argument("--force", action="store_true")
    s = sub.add_parser("fetch"); s.add_argument("id"); s.add_argument("--shelf", action="store_true")
    sub.add_parser("shelf")
    a = ap.parse_args()
    if a.cmd == "list":
        print(json.dumps({"current": current(), "styles": available()}, ensure_ascii=False, indent=1))
    elif a.cmd == "current":
        print(current())
    elif a.cmd == "shelf":
        print(json.dumps([{**info(p), "file": "shelf:" + p.name, "own": p.parent == SHELVES[1]} for p in shelf()], ensure_ascii=False, indent=1))
    else:
        out = apply(a.file, a.force) if a.cmd == "apply" else fetch(a.id, a.shelf)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        sys.exit(0 if out.get("ok") else 1)


if __name__ == "__main__":
    main()
