#!/usr/bin/env python3
"""
Compile every `TODO:` marker in the chapter markdown into one flat,
line-referenced checklist.

Convention (that's the whole system): when a note to yourself -- a reply
inside a `<!-- REVIEW -->` block, or a plain `<!-- ... -->` working note --
is an actual action item rather than discussion, write `TODO:` at the
start of what you have to do:

    <!-- REVIEW anchored to: "context in which they raise these histories"
    - **Tomas Ferreira-Lund** (2026-09-18T22:42:00Z): is this really something we discuss? ...
      - **Mara Ellison** (2026-09-19T14:16:00Z): TODO: reword this ...
    -->

Resolve it, then delete the marker (or the whole block if nothing else in
it is open) and regenerate. It is just a search for `TODO:` underneath,
so there is nothing to keep in sync and nothing to maintain on a round
that doesn't need it.

Usage:
    python3 scripts/checks/extract_todos.py                    # every chapter
    python3 scripts/checks/extract_todos.py 06-ellison-platonists
    make todos [CHAPTER=<id>]                           # writes build/todos.md

Skips scratch/generated files (names starting with `_`, `*_reviewed.md`).
Exit status is 0 either way -- this is a report, not a gate.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
import sys
import os
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS, chapter_files

TODO_RE = re.compile(r"\bTODO:\s*(.*)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*(?:\{[^}]*\})?\s*$")
REVIEW_OPEN_RE = re.compile(r'^\s*<!--\s*REVIEW\b(?P<head>.*)$')
ANCHOR_RE = re.compile(r'anchored to:\s*"(?P<a>.*?)"?(?:\s*\(\d+\))?\s*$')
NOTE_RE = re.compile(r"\bon \[\^(?P<k>[^\]\s]+)\]")
# who/when, for a reply line in a REVIEW block: "- **Name** (date): ..."
WHO_RE = re.compile(r"\*\*(?P<who>[^*]+)\*\*\s*\((?P<when>[^)]*)\)")


def scan(path: Path) -> list[dict]:
    items = []
    heading = None
    anchor = note = None
    in_review = False
    who = None
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        hm = HEADING_RE.match(line)
        if hm and not in_review:
            heading = hm.group(2)
            continue
        om = REVIEW_OPEN_RE.match(line)
        if om:
            in_review = True
            head = om.group("head")
            am = ANCHOR_RE.search(head)
            anchor = am.group("a") if am else None
            nm = NOTE_RE.search(head)
            note = nm.group("k") if nm else None
        wm = WHO_RE.search(line)
        if wm and in_review:
            who = f"{wm.group('who').strip()} ({wm.group('when')[:10]})"
        m = TODO_RE.search(line)
        if m:
            text = m.group(1).strip().rstrip("-> ").strip() or line.strip()
            items.append({"line": n, "heading": heading, "anchor": anchor, "note": note,
                          "who": who if in_review else None, "text": text})
        if in_review and line.strip().endswith("-->"):
            in_review = False
            anchor = note = who = None
    return items


def main():
    only = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None
    files = sorted(p for p in chapter_files()
                   if not p.name.startswith("_") and not p.stem.endswith("_reviewed")
                   and (only is None or p.stem == only))
    if only and not files:
        sys.exit(f"no chapter '{only}' in {CHAPTERS}")

    total = 0
    print("# Open TODOs\n")
    print("Every `TODO:` marker left in a review reply or working note. Resolve it, then delete "
          "the marker (or the whole block).\n")
    for path in files:
        items = scan(path)
        if not items:
            continue
        total += len(items)
        print(f"\n## {path.stem}\n")
        last = object()
        for it in items:
            if it["heading"] != last:
                print(f"\n### {it['heading'] or '(before the first heading)'}\n")
                last = it["heading"]
            ctx = ""
            if it["note"]:
                ctx = f" — on footnote [^{it['note']}]"
            elif it["anchor"]:
                ctx = f' — re: "{it["anchor"]}"'
            who = f" [{it['who']}]" if it["who"] else ""
            print(f"- [ ] {it['text']}{ctx} (`{Path(os.path.relpath(path, ROOT)).as_posix()}:{it['line']}`){who}")
    if not total:
        print("None found.")
    print(f"\n**{total} open TODO(s).**")


if __name__ == "__main__":
    main()
