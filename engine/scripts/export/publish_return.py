#!/usr/bin/env python3
"""
Build a chapter docx and copy it into the author-returns folder (the one
synced to Dropbox for your co-editor and readers), named consistently:

    <dest>/<chapter-id>/<date>_r<round>_<chapter-id>_<variant>.docx

See README.md's "Returning files to authors" section for the naming
convention this implements and why (round-numbering discipline, why dates
sort naturally, etc.).

Usage:

    python3 scripts/export/publish_return.py --id <chapter-id> --variant tracked-changes \
        --round 1 --dest ~/Dropbox/Author-Returns

    make publish-return CHAPTER=<id> VARIANT=tracked-changes ROUND=1 \
        DEST=~/Dropbox/Author-Returns

--variant is one of:
  tracked-changes     real Word tracked changes against the chapter's
                       baseline snapshot, with .to-author comments
                       (same build as `make chapter-docx-tracked`)
  to-author-comments  plain docx (no tracked changes), only .to-author
                       comments visible (same build as
                       `make chapter-docx-author`)
  clean                plain docx, no tracked changes, no comments at all
                       -- a clean read copy
  pair                 the baseline/current plain-docx pair for the
                       recipient's own Word Review > Compare (writes two
                       files, ..._pair-baseline.docx and
                       ..._pair-current.docx), with .to-author comments
                       included on both sides (same build as
                       `make chapter-docx-pair COMMENTMODE=author`)

--round is required and not inferred: bump it yourself each time a chapter
actually goes out to its author, not on every local rebuild, so the number
in the filename means "which version has the author seen" rather than
"how many times I ran this script". Prior rounds are left in place, not
overwritten -- the folder is meant to keep a paper trail.

--date defaults to today (YYYY-MM-DD, so filenames sort correctly).
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]
_TOOLS = str(_pl.Path(__file__).resolve().parents[2])   # the folder whose scripts/ this is (the project's, or the app's engine)

import argparse
import datetime
import shutil
import subprocess
import sys
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import chapter_path as _chapter_path, chapter_rel  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))


def build_tracked_changes(id_, docx_dir):
    subprocess.run(["python3", f"{_TOOLS}/scripts/export/build_tracked_md.py", "--id", id_], cwd=ROOT, check=True)
    out = docx_dir / f"{id_}-tracked.docx"
    subprocess.run(
        [
            "pandoc",
            f"build/_tracked/{id_}.md",
            "--defaults",
            "style/defaults/docx-tracked.yaml",
            "-M",
            "commentmode=author",
            "-o",
            str(out),
        ],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(["python3", f"{_TOOLS}/scripts/export/fix_table_cell_styles.py", str(out)], cwd=ROOT, check=True)
    return {"": out}


def build_to_author_comments(id_, docx_dir):
    out = docx_dir / f"{id_}-author.docx"
    subprocess.run(
        [
            "pandoc",
            chapter_rel(id_),
            "--defaults",
            "style/defaults/docx.yaml",
            "-M",
            "commentmode=author",
            "-o",
            str(out),
        ],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(["python3", f"{_TOOLS}/scripts/export/fix_table_cell_styles.py", str(out)], cwd=ROOT, check=True)
    return {"": out}


def build_clean(id_, docx_dir):
    import compare_docx  # local import: scripts/ is on sys.path (see above)

    out = docx_dir / f"{id_}-clean.docx"
    compare_docx.build_plain_docx(_chapter_path(id_), out, commentmode="clean")
    return {"": out}


def build_pair(id_, docx_dir):
    subprocess.run(
        [
            "python3",
            f"{_TOOLS}/scripts/export/compare_docx.py",
            "--id",
            id_,
            "--pair-only",
            "--commentmode",
            "author",
        ],
        cwd=ROOT,
        check=True,
    )
    return {
        "-baseline": docx_dir / f"{id_}-baseline.docx",
        "-current": docx_dir / f"{id_}-current.docx",
    }


BUILDERS = {
    "tracked-changes": build_tracked_changes,
    "to-author-comments": build_to_author_comments,
    "clean": build_clean,
    "pair": build_pair,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True, help="chapter id, e.g. 16-gourinat-19th-century-philologists")
    ap.add_argument("--variant", required=True, choices=sorted(BUILDERS))
    ap.add_argument("--round", required=True, type=int, help="bump only when actually sending this out")
    ap.add_argument("--dest", required=True, help="root of the synced author-returns folder")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD; defaults to today")
    args = ap.parse_args()

    chapter_path = _chapter_path(args.id)
    if not chapter_path.exists():
        raise SystemExit(f"no such chapter: {chapter_path}")

    date = args.date or datetime.date.today().isoformat()
    docx_dir = ROOT / "build" / "docx"
    docx_dir.mkdir(parents=True, exist_ok=True)

    print(f"building {args.variant} for {args.id} ...")
    built = BUILDERS[args.variant](args.id, docx_dir)

    dest_dir = Path(args.dest).expanduser() / args.id
    dest_dir.mkdir(parents=True, exist_ok=True)

    for suffix, src in built.items():
        if not src.exists():
            raise SystemExit(f"expected build output missing: {src}")
        variant_label = args.variant + suffix
        dest_name = f"{date}_r{args.round}_{args.id}_{variant_label}.docx"
        dest_path = dest_dir / dest_name
        shutil.copy2(src, dest_path)
        print(f"wrote {dest_path}")


if __name__ == "__main__":
    main()
