#!/usr/bin/env python3
"""
macOS-only alternative to `make chapter-docx-compare`: builds the plain
baseline/current docx pair (same as compare_docx.py --pair-only) and then
drives real Microsoft Word -- not LibreOffice -- to run its own
Application.CompareDocuments over them, via a VBA macro triggered through
AppleScript/osascript.

One-time setup required first: see scripts/export/word_compare_macro.bas for the
macro to paste into Word's Normal template. Nothing here can install that
macro for you -- Word's own macro security requires a human to paste and
trust it once; after that this script drives it with no further manual
steps.

    python3 scripts/export/compare_docx_word.py --id <chapter-id>

Writes build/docx/<id>-word-compare.docx.

Why this exists alongside chapter-docx-compare (LibreOffice) and
chapter-docx-pair (manual Word compare): LibreOffice's headless compare
has two known failure modes on this pipeline -- it crashes outright on
comment-bearing input (see compare_docx.py's docstring), and separately
it's been observed getting SIGKILLed on at least one real chapter, most
likely a macOS memory-pressure (jetsam) kill on a large/complex document,
not something this pipeline can fix from the Python side. Since Word's
own compare is the actual target the editorial process cares about
anyway, driving it directly removes LibreOffice from this path entirely
-- at the cost of the one-time macro setup, and of only working on a Mac
with Word installed and that macro present.

Like chapter-docx-pair, both files carry .to-author comments by default
(commentmode=author) since this never touches LibreOffice's
CompareDocuments dispatch -- that's what forces commentmode=clean on the
chapter-docx-compare path, not a Word limitation. Pass --commentmode to
change it.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import platform
import subprocess
import sys
import time
import tempfile
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BASELINES, make_target, chapter_path as _chapter_path  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))

from compare_docx import build_plain_docx  # noqa: E402

MACRO_NAME = "CompareDocsCLI"


ARGS_FILE = Path.home() / ".visions_compare_args.txt"


POLL_TIMEOUT_SECONDS = 180
POLL_INTERVAL_SECONDS = 1


def run_word_compare(original_path: Path, revised_path: Path, output_path: Path) -> None:
    # The macro takes no arguments -- Word's AppleScript dictionary
    # rejected the "run VB macro ... macro parameters {...}" form when
    # tested (syntax error right after the macro name), so instead we
    # write the three paths here and the macro reads them back. See
    # word_compare_macro.bas's docstring for the matching VBA side.
    output_path = output_path.resolve()
    done_marker = output_path.with_name(output_path.name + ".done")
    error_marker = output_path.with_name(output_path.name + ".error")
    done_marker.unlink(missing_ok=True)
    error_marker.unlink(missing_ok=True)

    ARGS_FILE.write_text(
        f"{original_path.resolve()}\n{revised_path.resolve()}\n{output_path}\n",
        encoding="utf-8",
    )
    script = f'tell application "Microsoft Word" to run VB macro macro name "{MACRO_NAME}"'
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(
            "osascript failed calling the Word macro -- most likely it hasn't been "
            "set up yet (see scripts/export/word_compare_macro.bas) or its name/module "
            f"doesn't match {MACRO_NAME!r}. stderr:\n{result.stderr}"
        )

    # CompareDocsCLI (what osascript just called) only schedules the real
    # work via Application.OnTime and returns immediately -- see
    # word_compare_macro.bas's docstring for why. So osascript returning
    # successfully here does NOT mean the compare finished; poll for the
    # sentinel file CompareDocsCLI_Run writes when it actually completes.
    print("macro scheduled the compare; waiting for Word to finish ...")
    waited = 0.0
    while waited < POLL_TIMEOUT_SECONDS:
        if error_marker.exists():
            message = error_marker.read_text(encoding="utf-8").strip()
            error_marker.unlink(missing_ok=True)
            raise SystemExit(f"Word macro reported an error: {message}")
        if done_marker.exists() and output_path.exists():
            done_marker.unlink(missing_ok=True)
            return
        time.sleep(POLL_INTERVAL_SECONDS)
        waited += POLL_INTERVAL_SECONDS

    raise SystemExit(
        f"timed out after {POLL_TIMEOUT_SECONDS}s waiting for Word to finish the "
        f"compare (no {done_marker.name} appeared) -- check whether Word crashed "
        "or is stuck on a dialog"
    )


def main():
    if platform.system() != "Darwin":
        raise SystemExit("compare_docx_word.py only works on macOS, driving a local Word install")

    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    ap.add_argument(
        "--commentmode",
        choices=["clean", "author", "internal"],
        default="author",
        help="both files are built with this mode (default: author, unlike "
        "chapter-docx-compare -- see module docstring for why that's safe here)",
    )
    args = ap.parse_args()

    chapter_path = _chapter_path(args.id)
    baseline_path = BASELINES / f"{args.id}.md"
    if not chapter_path.exists():
        raise SystemExit(f"no such chapter: {chapter_path}")
    if not baseline_path.exists():
        raise SystemExit(
            f"no baseline snapshot for {args.id} ({baseline_path} doesn't exist) -- "
            f"see `make {make_target('baseline', args.id)}`"
        )

    docx_dir = ROOT / "build" / "docx"
    docx_dir.mkdir(parents=True, exist_ok=True)
    out_path = docx_dir / f"{args.id}-word-compare.docx"

    with tempfile.TemporaryDirectory(prefix="compare_docx_word_") as tmp:
        tmp_path = Path(tmp)
        old_docx = tmp_path / "old.docx"
        new_docx = tmp_path / "new.docx"
        print(f"building baseline docx from {baseline_path} ...")
        build_plain_docx(baseline_path, old_docx, commentmode=args.commentmode)
        print(f"building current docx from {chapter_path} ...")
        build_plain_docx(chapter_path, new_docx, commentmode=args.commentmode,
                         keep_review=(args.commentmode == "internal"),
                         keep_author=(args.commentmode == "author"))
        print("running Word's Application.CompareDocuments via AppleScript ...")
        run_word_compare(old_docx, new_docx, out_path)

    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
