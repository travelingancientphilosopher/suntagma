#!/usr/bin/env python3
"""
Alternative to `make chapter-docx-tracked`: instead of our own
markdown-level diff (scripts/export/build_tracked_md.py + track-changes.lua),
build a plain docx from the baseline and one from the current chapter
text, then have LibreOffice's own document-compare engine (the same
one behind Writer's Edit > Track Changes > Compare Document) produce
the tracked-changes docx by diffing them directly at the rendered-docx
level.

    python3 scripts/export/compare_docx.py --id 16-gourinat-19th-century-philologists

Writes build/docx/<id>-compare.docx.

With --pair-only, skips the LibreOffice compare step entirely and just
writes the two plain docx files it would otherwise feed into that
step -- build/docx/<id>-baseline.docx and build/docx/<id>-current.docx
-- so you can run Word's own Review > Compare on them by hand instead
(e.g. when you want Word's compare UI/output specifically, or don't
have/trust the LibreOffice path for this chapter):

    python3 scripts/export/compare_docx.py --id <chapter-id> --pair-only

Both files go through the same REVIEW-block / "Unplaced review
comments" stripping that build_tracked_md.py applies (see that
module's docstring), so that internal-only content doesn't show up as
a spurious diff in Word's compare either.

Unlike the LibreOffice path, --pair-only can carry live editorial
comments: add --commentmode author (only .to-author comments) or
--commentmode internal (all editorial comments) and both files are
built with that mode instead of the default commentmode=clean. This is
safe here specifically because --pair-only never touches soffice --
the comment-bearing-input crash described below is a LibreOffice
CompareDocuments limitation, not a Word one. Word's own compare merges
comments from both sides into the result in the ordinary way, right
alongside the tracked text changes.

    python3 scripts/export/compare_docx.py --id <chapter-id> --pair-only --commentmode author

Why this is worth having alongside chapter-docx-tracked, not instead
of it: LibreOffice's compare is a mature, general algorithm operating
on real docx content, so it handles some things our from-scratch text
diff can't:

  - footnotes come out as real Word footnote references (ours renders
    `[^6]:` reference-style markdown text, since the diff runs before
    pandoc ever turns it into a native footnote)
  - it has its own paragraph/table matching, independent of the
    similarity-pairing heuristic in build_tracked_md.py -- useful as a
    cross-check that our diff's word-level/whole-block calls look
    right
  - it doesn't need any of track-changes.lua's raw-OOXML machinery, so
    none of the table/comment caveats documented in "Tracked changes
    against the original ingest" apply to its table handling

The real limitation, and why this ISN'T simply the better option: the
docx handed to LibreOffice's compare is always built with
commentmode=clean (no .editorial/.to-author comments at all) on BOTH
sides. Tested directly: running the headless CompareDocuments dispatch
on a docx that already contains Word comments reliably crashes
soffice (it tries to raise a UI dialog that has nowhere to go in
headless mode). So this path has no view of editorial comments --
use chapter-docx-tracked when those need to be in the same build as
the tracked changes; use this one for a second opinion on the text/
table diff itself, or when a chapter's comments have already been
resolved and stripped.

Requires LibreOffice (`soffice`) and PyUNO, both already present in
this environment. Spawns its own throwaway `soffice --headless`
listener on a private port and profile dir, does the compare, and
terminates it again -- nothing is left running.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]
_TOOLS = str(_pl.Path(__file__).resolve().parents[2])   # the folder whose scripts/ this is (the project's, or the app's engine)

import argparse
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BASELINES, make_target, chapter_path as _chapter_path  # noqa: E402
PYUNO_PATH = "/usr/lib/libreoffice/program"

sys.path.insert(0, PYUNO_PATH)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_tracked_md import (  # noqa: E402
    REVIEW_BLOCK_RE,
    UNPLACED_SECTION_RE,
    split_frontmatter,
    strip_internal_only,
)


def wait_port(host: str, port: int, timeout: float = 30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


def write_stripped_md(md_path: Path, tmp_path: Path, keep_review: bool = False,
                      keep_author: bool = False) -> None:
    """Copy md_path to tmp_path with REVIEW blocks and the trailing
    "Unplaced review comments" section removed from the body (frontmatter
    untouched) -- see build_tracked_md.strip_internal_only. Both compare
    paths (LibreOffice and the --pair-only manual-Word-compare files) go
    through this so that internal-only content never shows up as a
    spurious diff.

    keep_review=True (used for the CURRENT side of a --pair-only
    --commentmode internal build) leaves the `<!-- REVIEW -->` blocks in,
    so review-comments.lua can turn them into real Word comments; the
    trailing "Unplaced review comments" section is still dropped."""
    text = md_path.read_text(encoding="utf-8")
    frontmatter, body = split_frontmatter(text)
    if keep_review:
        body = UNPLACED_SECTION_RE.sub("", body)
    else:
        # keep_author: leave the `<!-- REVIEW-AUTHOR -->` blocks (author-facing
        # comments) in, strip the internal-only ones
        body = strip_internal_only(body, keep_author=keep_author)
    tmp_path.write_text(frontmatter + body, encoding="utf-8")


def build_plain_docx(md_path: Path, out_path: Path, commentmode: str = "clean",
                     keep_review: bool = False, keep_author: bool = False) -> None:
    """Build a plain (no tracked changes) docx from a chapter markdown
    file, via the normal author-facing defaults. commentmode defaults to
    "clean" (no comments at all) -- see module docstring for why that's
    forced for the LibreOffice-compare path specifically; --pair-only
    can pass "author" or "internal" instead, since those files are just
    handed to Word directly and never go near soffice. Strips REVIEW/
    Unplaced-review-comments content first either way (write_stripped_md)."""
    with tempfile.TemporaryDirectory(prefix="compare_docx_stripped_") as tmp:
        stripped_md = Path(tmp) / md_path.name
        write_stripped_md(md_path, stripped_md, keep_review=keep_review, keep_author=keep_author)
        subprocess.run(
            [
                "pandoc",
                str(stripped_md),
                "--defaults",
                "style/defaults/docx.yaml",
                # the stripped copy lives in a temp dir, so the chapter's relative
                # `bibliography: ../bib/volume.bib` must resolve from chapters/ instead
                "--resource-path=chapters:.",
                "-M",
                f"commentmode={commentmode}",
                "-o",
                str(out_path),
            ],
            cwd=ROOT,
            check=True,
        )
        subprocess.run(
            ["python3", f"{_TOOLS}/scripts/export/fix_table_cell_styles.py", str(out_path)],
            cwd=ROOT,
            check=True,
        )


def run_compare(old_docx: Path, new_docx: Path, out_docx: Path, port: int = 2003) -> None:
    import uno
    from com.sun.star.beans import PropertyValue

    def mkprop(name, value):
        p = PropertyValue()
        p.Name = name
        p.Value = value
        return p

    with tempfile.TemporaryDirectory(prefix="lo_profile_") as profile_dir:
        proc = subprocess.Popen(
            [
                "soffice",
                "--headless",
                "--invisible",
                "--nologo",
                "--nofirststartwizard",
                "--norestore",
                f"--accept=socket,host=localhost,port={port};urp;",
                f"-env:UserInstallation=file://{profile_dir}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            if not wait_port("localhost", port, timeout=45):
                raise SystemExit(
                    "soffice never opened its UNO listener port -- "
                    "is LibreOffice installed and working (`soffice --version`)?"
                )

            local_ctx = uno.getComponentContext()
            resolver = local_ctx.ServiceManager.createInstanceWithContext(
                "com.sun.star.bridge.UnoUrlResolver", local_ctx
            )
            ctx = None
            for _ in range(30):
                try:
                    ctx = resolver.resolve(
                        f"uno:socket,host=localhost,port={port};urp;StarOffice.ComponentContext"
                    )
                    break
                except Exception:
                    time.sleep(0.5)
            if ctx is None:
                raise SystemExit("could not establish a UNO connection to soffice")

            smgr = ctx.ServiceManager
            desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
            dispatcher = smgr.createInstanceWithContext("com.sun.star.frame.DispatchHelper", ctx)

            doc = desktop.loadComponentFromURL(
                new_docx.resolve().as_uri(), "_blank", 0, (mkprop("Hidden", True),)
            )
            try:
                frame = doc.getCurrentController().getFrame()
                dispatcher.executeDispatch(
                    frame,
                    ".uno:CompareDocuments",
                    "",
                    0,
                    (mkprop("URL", old_docx.resolve().as_uri()),),
                )
                doc.storeToURL(
                    out_docx.resolve().as_uri(),
                    (mkprop("FilterName", "MS Word 2007 XML"), mkprop("Overwrite", True)),
                )
            finally:
                doc.close(False)
            desktop.terminate()
        finally:
            # Best-effort: terminate() above usually ends soffice cleanly;
            # this catches the case where the compare crashed soffice
            # outright (seen with comment-bearing input -- see docstring).
            if proc.poll() is None:
                time.sleep(1)
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument("--port", type=int, default=2003)
    ap.add_argument(
        "--pair-only",
        action="store_true",
        help="skip the LibreOffice compare step; just write the baseline/"
        "current plain docx pair for a manual Word Review > Compare",
    )
    ap.add_argument(
        "--commentmode",
        choices=["clean", "author", "internal"],
        default="clean",
        help="only applies with --pair-only (the LibreOffice compare path "
        "always forces clean -- see module docstring); 'author' includes "
        ".to-author comments in both files, 'internal' includes all "
        "editorial comments",
    )
    ap.add_argument(
        "--since",
        metavar="WHEN",
        help="take the baseline from the chapter as it was at WHEN instead of the saved baseline snapshot "
        "(which is left untouched): a date or time (2026-12-02, '2026-12-02 22:30', yesterday, '6 hours ago'; a "
        "date alone = end of that day), 'sent' (the newest build snapshot that differs from the current text), "
        "or a git ref. Uses the build snapshots in sent/ (they include uncommitted text) and git history.",
    )
    args = ap.parse_args()

    if args.commentmode != "clean" and not args.pair_only:
        raise SystemExit(
            "--commentmode only applies with --pair-only -- the LibreOffice "
            "compare step always needs commentmode=clean (see module docstring)"
        )

    chapter_path = _chapter_path(args.id)
    baseline_path = BASELINES / f"{args.id}.md"
    if not chapter_path.exists():
        raise SystemExit(f"no such chapter: {chapter_path}")
    if args.since:
        import sent_version
        label, text = sent_version.resolve_since(args.id, args.since)
        baseline_path = ROOT / "build" / "_since" / f"{args.id}.md"
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(text, encoding="utf-8")
        print(f"baseline: {label}")
    elif not baseline_path.exists():
        raise SystemExit(
            f"no baseline snapshot for {args.id} ({baseline_path} doesn't exist) -- "
            f"see `make {make_target('baseline', args.id)}`"
        )

    docx_dir = ROOT / "build" / "docx"
    docx_dir.mkdir(parents=True, exist_ok=True)

    if args.pair_only:
        baseline_out = docx_dir / f"{args.id}-baseline.docx"
        current_out = docx_dir / f"{args.id}-current.docx"
        print(f"building baseline docx from {baseline_path} (commentmode={args.commentmode}) ...")
        build_plain_docx(baseline_path, baseline_out, commentmode=args.commentmode)
        print(f"building current docx from {chapter_path} (commentmode={args.commentmode}) ...")
        build_plain_docx(chapter_path, current_out, commentmode=args.commentmode,
                         keep_review=(args.commentmode == "internal"),
                         keep_author=(args.commentmode == "author"))
        print(f"wrote {baseline_out}")
        print(f"wrote {current_out}")
        print(
            "In Word: open the current file, then Review > Compare > "
            "Compare... and set the baseline file as the 'Original document'."
        )
        if args.commentmode != "clean":
            print(
                "Note: both files carry live comments -- Word's compare will "
                "merge comments from both sides into the result, alongside "
                "the tracked text changes."
            )
        return

    if shutil.which("soffice") is None:
        raise SystemExit("soffice (LibreOffice) not found on PATH")

    out_path = docx_dir / f"{args.id}-compare.docx"

    with tempfile.TemporaryDirectory(prefix="compare_docx_") as tmp:
        tmp_path = Path(tmp)
        old_docx = tmp_path / "old.docx"
        new_docx = tmp_path / "new.docx"
        print(f"building baseline docx from {baseline_path} ...")
        build_plain_docx(baseline_path, old_docx)
        print(f"building current docx from {chapter_path} ...")
        build_plain_docx(chapter_path, new_docx)
        print("running LibreOffice document compare ...")
        run_compare(old_docx, new_docx, out_path, port=args.port)

    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
