#!/usr/bin/env python3
"""
(Re)set a chapter's baseline snapshot: the reference point
`scripts/export/build_tracked_md.py` diffs the current chapter against to
produce tracked changes for `make chapter-docx-tracked`.

    python3 scripts/roundtrip/set_baseline.py --id 16-gourinat-19th-century-philologists

By default, sets the baseline to the chapter's CURRENT text. Run this
by hand whenever you want to reset the diff point -- e.g. after a co-editor or
an author's review round has been folded in and accepted, so the next
tracked-changes build starts counting from there instead of showing
every edit since the original ingest.

`make ingest` already does this automatically on first ingest, so in
the normal case you never need --ref: the baseline is already the
original ingested version. --ref exists for the one-time case where a
chapter was ingested and edited BEFORE the baseline mechanism existed
(or the baseline file was otherwise lost/never set at the right
moment), and the original ingested version is only recoverable from git
history:

    python3 scripts/roundtrip/set_baseline.py --id 16-gourinat-19th-century-philologists \\
        --ref a1b2c3d

--ref accepts anything `git show <ref>:<path>` understands: a commit
hash, a tag, or a relative ref like HEAD~3. Find the right commit with
`git log -- chapters/<id>.md` (the "Scaffold..." or "Preserve existing
comments..." style commit right after the original `make ingest` is
usually the one you want) or `git log -p -- chapters/<id>.md` to see
the actual diffs and confirm which commit is the pre-edit version.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import subprocess
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BASELINES, chapter_path as _chapter_path, chapter_rel  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True, help="chapter id, e.g. 16-gourinat-19th-century-philologists")
    ap.add_argument(
        "--ref",
        default=None,
        help="git commit/tag/ref to pull the chapter's original text from, instead of the "
        "current working copy (e.g. a commit hash from `git log -- chapters/<id>.md`)",
    )
    args = ap.parse_args()

    chapter_path = _chapter_path(args.id)
    baseline_dir = BASELINES
    baseline_dir.mkdir(exist_ok=True)
    baseline_path = baseline_dir / f"{args.id}.md"

    if args.ref:
        rel_path = chapter_rel(args.id)
        result = subprocess.run(
            ["git", "show", f"{args.ref}:{rel_path}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise SystemExit(
                f"couldn't read {rel_path} at {args.ref}:\n{result.stderr.strip()}\n"
                f"Check the ref with `git log -- {rel_path}` first."
            )
        baseline_path.write_text(result.stdout, encoding="utf-8")
        print(f"baseline for {args.id} set to its content at {args.ref} -> {baseline_path}")
    else:
        if not chapter_path.exists():
            raise SystemExit(f"no such chapter: {chapter_path}")
        baseline_path.write_text(chapter_path.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"baseline for {args.id} reset to the current chapter text -> {baseline_path}")


if __name__ == "__main__":
    main()
