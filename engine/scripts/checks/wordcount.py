#!/usr/bin/env python3
"""
Report word counts for every chapter against the volume's target range,
using pandoc's own word count (via a plain-text render) so numbers match
what pandoc would tell you about the same file directly.

    python3 scripts/checks/wordcount.py            # all chapters
    python3 scripts/checks/wordcount.py CHAPTER_ID  # one chapter
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import subprocess
import sys
from pathlib import Path

import toc as tocmod

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS
TOC = CHAPTERS / "_toc.yaml"


def word_count(path: Path) -> int:
    # Strip editorial/to-author comment text and citation keys before
    # counting, so review notes and @keys don't inflate the figure.
    text = subprocess.run(
        [
            "pandoc",
            str(path),
            "-M",
            "commentmode=clean",
            "--lua-filter",
            str(ROOT / "style" / "filters" / "comments.lua"),
            "-t",
            "plain",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return len(text.split())


def main():
    volume, entries = tocmod.load()
    target_lo, target_hi = (volume.get("word_target_per_chapter") or [None, None])[:2]   # no target set: no flags
    only = sys.argv[1] if len(sys.argv) > 1 else None

    total = 0
    rows = []
    for entry in entries:
        if only and entry.id != only:
            continue
        path = entry.path
        if not path.exists():
            continue
        n = word_count(path)
        total += n
        is_frontmatter = entry.number is None
        lo, hi = (None, None) if is_frontmatter else (target_lo, target_hi)
        flag = ""
        if lo is not None and hi is not None:
            if n < lo:
                flag = f"  (under {lo})"
            elif n > hi:
                flag = f"  (over {hi})"
        rows.append((entry.id, n, flag))

    width = max(len(r[0]) for r in rows) if rows else 0
    for chapter_id, n, flag in rows:
        print(f"{chapter_id.ljust(width)}  {n:>6}{flag}")
    if not only:
        print("-" * (width + 10))
        target = volume.get("word_target_total")
        print(f"{'TOTAL'.ljust(width)}  {total:>6}" + (f"   (volume target: ~{target:,})" if target else ""))


if __name__ == "__main__":
    main()
