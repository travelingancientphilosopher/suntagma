#!/usr/bin/env python3
"""
Full editorial round-trip import: pulls BOTH tracked-changes text edits
(accepted) AND Word comment threads out of a returned .docx, producing a
fresh markdown draft to review against the current chapter.

    python3 scripts/roundtrip/import_review.py \\
        --docx path/to/returned.docx \\
        --md chapters/16-gourinat-19th-century-philologists.md

Writes chapters/16-gourinat-19th-century-philologists_reviewed.md by
default (--out to change it).

Unlike `make import` / scripts/roundtrip/extract_comments.py (comments only), this
ALSO resolves any tracked-changes text edits in the returned docx --
accepting every insertion and deletion, via pandoc's own
`--track-changes=accept` (the same mechanism Word's own "Accept All
Changes" uses under the hood) -- before converting to markdown, using
the same NFC-normalization and run-merging ingest_docx.py applies to a
first ingest, so a review-round import is held to the same text quality
as the original.

Comments are then merged into THIS fresh conversion (not the old
chapter file) -- more reliable than `make import`'s approach of matching
a comment's anchor text against a possibly-diverged older revision,
since here the comment anchors and the accepted text both come from the
exact same document.

Always writes to a NEW file -- never overwrites the chapter directly.
Diff the output against the current chapter and rename it over the
original once you're happy; nothing is merged automatically, so you
keep full editorial control over every accepted change.

CAVEAT -- read before trusting this blindly: "accept all" means
literally every tracked insertion is kept and every tracked deletion is
removed, exactly as the reviewer left them, with no judgment applied.
If a reviewer's edits include something you'd want to reject outright
(not just accept-then-revert by hand), open the returned .docx yourself
in Word/LibreOffice first and use its own Accept/Reject-per-change UI,
or strip the changes you don't want before running this. This script
can't tell "an edit I'd have accepted" from "an edit I wouldn't" --
diff its output carefully rather than assuming accept-all matches your
own judgment.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import subprocess
import unicodedata
from pathlib import Path

from extract_comments import merge_comments_into_text
from ingest_docx import highlight_spans_to_md, merge_adjacent_emphasis

from project import ROOT  # the volume's folder (scripts/common/project.py)


def convert_accepted(docx_path: Path) -> str:
    """Pandoc-convert docx to markdown with all tracked changes accepted,
    then apply the same normalization ingest_docx.py applies on a first
    ingest -- kept identical deliberately, so a review-round import isn't
    held to a lower text-quality bar than the original ingest was."""
    raw = subprocess.run(
        [
            "pandoc",
            str(docx_path),
            "--track-changes=accept",
            "--wrap=none",
            "-t",
            "markdown+smart",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    raw = unicodedata.normalize("NFC", raw)
    raw = merge_adjacent_emphasis(raw)
    raw = highlight_spans_to_md(raw)
    return raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--docx", required=True, type=Path, help="the returned/reviewed .docx")
    ap.add_argument(
        "--md", required=True, type=Path,
        help="the current chapter markdown -- used only for its YAML frontmatter, "
        "which the returned docx doesn't carry",
    )
    ap.add_argument("--out", type=Path, help="default: <md-stem>_reviewed.md next to --md")
    args = ap.parse_args()

    out_path = args.out or args.md.with_name(args.md.stem + "_reviewed.md")

    current = args.md.read_text(encoding="utf-8")
    m = re.match(r"^---\n.*?\n---\n", current, re.DOTALL)
    frontmatter = m.group(0) if m else ""
    if not frontmatter:
        print(f"warning: no YAML frontmatter found in {args.md} -- output will have none either")

    body = convert_accepted(args.docx)
    full_text = (frontmatter + "\n" + body) if frontmatter else body

    full_text, n_placed, n_unplaced, n_skipped = merge_comments_into_text(
        args.docx, full_text, existing_text=current
    )

    out_path.write_text(full_text, encoding="utf-8")
    print(f"wrote {out_path}")
    print(f"comments: {n_placed} placed as <!-- REVIEW --> blocks, {n_unplaced} unplaced"
          + (" -- check the 'Unplaced review comments' section at the end of the file" if n_unplaced else ""))
    if n_skipped:
        print(f"{n_skipped} already present in the chapter as an .editorial/.to-author span -- skipped as duplicates.")
    print(
        "\nTracked-changes text edits were ACCEPTED (every insertion kept, every deletion "
        "removed) -- see this script's own docstring for why that's not the same as your own "
        "editorial judgment. Diff before relying on it, then rename over the original once "
        f"you're happy:\n  diff {args.md} {out_path}"
    )


if __name__ == "__main__":
    main()
