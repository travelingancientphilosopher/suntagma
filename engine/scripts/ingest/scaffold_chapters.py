#!/usr/bin/env python3
"""
Create a chapter markdown stub for every chapter listed in chapters/_toc.yaml
that doesn't already have a file. Safe to re-run -- never overwrites an
existing chapter file.

    python3 scripts/ingest/scaffold_chapters.py

A new chapter is added to `contents:` in _toc.yaml as a map carrying the values
its frontmatter starts from (they are used ONCE, here; afterwards the chapter
file is the only place they live and the seed can be deleted from the toc):

      - id: 19-someone-topic
        title: "Working title"
        authors:
          - {name: "Jane Doe", affiliation: "University of X", email: "jane@x.edu"}
          - "A. N. Other"
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import toc as tocmod  # noqa: E402

PLAIN = re.compile(r"^[A-Za-zÀ-ÿĀ-ž0-9][A-Za-zÀ-ÿĀ-ž0-9 .,@/_\-]*$")

STUB_BODY = """
## [Editorial: to fill in]

_Ingest the author's Word file into this chapter with `make ingest`
(chapter id `{id}`, see README), or draft directly in markdown if there
is no author file yet._
"""


def q(v) -> str:
    s = str(v)
    return s if PLAIN.match(s) and ": " not in s and s.lower() not in ("yes", "no", "true", "false", "null") else json.dumps(s, ensure_ascii=False)


def frontmatter(entry):
    seed = entry.seed
    lines = ["---", f"title: {q(seed.get('title') or '[fill in]')}", "author:"]
    for a in seed.get("authors") or ["[fill in]"]:
        d = a if isinstance(a, dict) else {"name": a}
        lines.append(f"  - name: {q(d['name'])}")
        for k in ("affiliation", "email", "orcid"):
            if d.get(k):
                lines.append(f"    {k}: {q(d[k])}")
    lines += ["bibliography: bib/volume.bib", f"status: {q(seed.get('status', 'stub'))}", "---"]
    return "\n".join(lines)


def main():
    _, entries = tocmod.load()
    created, skipped = [], []
    for entry in entries:
        path = entry.path
        if path.exists():
            skipped.append(path.name)
            continue
        path.write_text(frontmatter(entry) + "\n" + STUB_BODY.format(id=entry.id), encoding="utf-8")
        created.append(path.name)

    print(f"created {len(created)} chapter stub(s):")
    for name in created:
        print(f"  {name}")
    if skipped:
        print(f"skipped {len(skipped)} existing file(s) (left untouched)")


if __name__ == "__main__":
    main()
