#!/usr/bin/env python3
"""
One-step export for a GENERAL REVIEW round, for the editors and the authors alike:

  * ONE PDF of the whole volume (every chapter in _toc.yaml order; a stub gets a placeholder page and a "(TBC)" Contents entry), with a Contents page, with a single
    combined bibliography at the end -- each chapter's own bibliography is taken out, everything cited
    anywhere in the volume (plus each chapter's `nocite` entries) is listed once, alphabetically;
    footnote numbers restart in every chapter, as they do in the Word files;
  * one WORD file per chapter, built exactly like `make chapter-docx-*` (so they keep that chapter's own
    bibliography and can be sent to its author and imported again afterwards).
    Each Word file shows its length (text and notes, bibliography excluded) under its "Chapter N" line; NOWORDCOUNT=1 leaves that off.

    python3 scripts/export/review_export.py
    make review-export [COMMENTMODE=clean|author|internal] [OUT=<dir>] [INCLUDESTUBS=1] [NOPDF=1] [NODOCX=1] [NOWORDCOUNT=1] [NOSNAPSHOT=1]

Comments: `clean` (the default) leaves every editorial and to-author note out, which is what you want when the same
set goes to everybody. `author` keeps the to-author comments (each author would see the other chapters' notes to
their authors), `internal` keeps all of them. The PDF is always clean (style/defaults/pdf.yaml).

INTERNAL SET for the editors:   make review-export-internal [PDF=1] [INCLUDESTUBS=1] [OUT=<dir>]
Word files with ALL comments (editorial and to-author), written to build/review/<date>-internal/ so the clean set is
never overwritten. No PDF (it is always clean) unless PDF=1. The sent version of each chapter IS recorded (as for every
Word build), so that the file you and your co-editor mark up can be imported again with `make import`;
NOSNAPSHOT=1 skips that.

Output goes to build/review/<date>/ :  review_<date>.pdf   and   chapters/<id>.docx

Unless NOSNAPSHOT, each Word file also records the version it was built from (scripts/roundtrip/sent_version.py), as
`make chapter-docx-author` does, so that a returned file can be imported against exactly what was sent.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]
_TOOLS = str(_pl.Path(__file__).resolve().parents[2])   # the folder whose scripts/ this is (the project's, or the app's engine)

import argparse
import datetime
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chapter_meta as cm  # noqa: E402
import toc as tocmod  # noqa: E402
import final_wordcount as fwc  # noqa: E402

from project import ROOT  # the volume's folder (scripts/common/project.py)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, **kw)


def status_of(path: Path) -> str:
    meta, _, _ = cm.read_frontmatter(path.read_text(encoding="utf-8"))
    return str((meta or {}).get("status") or "").strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, help="default: build/review/<date>")
    ap.add_argument("--commentmode", default="clean", choices=["clean", "author", "internal"])
    ap.add_argument("--include-stubs", action="store_true")
    ap.add_argument("--no-pdf", action="store_true")
    ap.add_argument("--no-docx", action="store_true")
    ap.add_argument("--no-contents", action="store_true", help="PDF without the Contents page (to find out what breaks a build)")
    ap.add_argument("--no-stub-pages", action="store_true", help="PDF without placeholder pages for stubs")
    ap.add_argument("--no-wordcount", action="store_true", help="leave the word count off the chapters' Word files")
    ap.add_argument("--no-abstract", action="store_true", help="leave the chapter abstracts out of the PDF and the Word files")
    ap.add_argument("--no-snapshot", action="store_true", help="don't record the sent version of each chapter")
    ap.add_argument("--internal", action="store_true",
                    help="the editors' set: all comments in the Word files, no PDF "
                    "(unless --with-pdf), output in build/review/<date>-internal")
    ap.add_argument("--with-pdf", action="store_true", help="with --internal: build the (clean) PDF as well")
    args = ap.parse_args()
    if args.internal:
        args.commentmode = "internal"
        args.no_pdf = not args.with_pdf

    today = datetime.date.today().isoformat()
    out = (args.out if args.out else ROOT / "build" / "review" / (today + ("-internal" if args.internal else "")))
    out = out if out.is_absolute() else ROOT / out
    docx_dir = out / "chapters"
    out.mkdir(parents=True, exist_ok=True)

    _, entries = tocmod.load()
    chapters = [e for e in entries if e.path.exists() and (args.include_stubs or status_of(e.path) != "stub")]
    skipped = [e.id for e in entries if e.path.exists() and e not in chapters]
    print(f"{len(chapters)} chapter(s) in the export" + (f"; stubs (placeholder page, TBC in the Contents): {', '.join(skipped)}" if skipped else ""))
    problems: list[str] = []
    written: list[Path] = []

    # --- the PDF ---------------------------------------------------------
    if not args.no_pdf:
        vol = ROOT / "build" / "_volume_review.md"
        cmd = [sys.executable, f"{_TOOLS}/scripts/export/assemble_volume.py", "--out", str(vol), "--combined-bibliography", "--restart-sections"]
        cmd.append("--stamp")
        if not args.no_contents:
            cmd.append("--contents")
        if not args.no_stub_pages:
            cmd.append("--stub-pages")
        if args.include_stubs:
            cmd.append("--include-stubs")
        r = run(cmd)
        print(r.stdout.strip())
        if r.returncode:
            problems.append(f"assembling the volume failed: {r.stderr.strip()[-300:]}")
        else:
            pdf = out / f"review_{today}.pdf"
            r = run(["pandoc", str(vol), "--defaults", "style/defaults/pdf.yaml", *(["-M", "noabstract=true"] if args.no_abstract else []), "-o", str(pdf)])
            warns = sorted({ln for ln in r.stderr.splitlines() if "WARNING" in ln and "Citeproc" in ln})
            if r.returncode or not pdf.exists():
                log = (r.stderr + "\n" + r.stdout)
                logfile = out / "pdf-build.log"
                logfile.write_text(log, encoding="utf-8")
                lines = log.splitlines()
                # the first real error: a LaTeX "! ..." line (with the "l.123 ..." context after it) or a filter error
                i = next((k for k, ln in enumerate(lines) if ln.startswith("!") or "Error running filter" in ln
                          or "Lua error" in ln or ln.startswith("[WARNING] Could not")), None)
                detail = " | ".join(x.strip() for x in lines[i:i + 4] if x.strip()) if i is not None else "no error line found"
                problems.append(f"PDF build failed: {detail[:400]}  (full log: {logfile.relative_to(ROOT) if logfile.is_relative_to(ROOT) else logfile})")
            else:
                written.append(pdf)
            for w in warns:
                problems.append(w.replace("[WARNING] ", "").strip() + " -- not in the combined bibliography")

    # --- one Word file per chapter ---------------------------------------
    if not args.no_docx:
        docx_dir.mkdir(parents=True, exist_ok=True)
        for e in chapters:
            if not args.no_snapshot:
                run([sys.executable, f"{_TOOLS}/scripts/roundtrip/sent_version.py", "snapshot", "--id", e.id])
            target = docx_dir / f"{e.id}.docx"
            wc_args: list[str] = []
            if not args.no_wordcount and status_of(e.path) != "stub":
                try:       # the chapter's length (text + notes, no bibliography) goes on its "Chapter N" line
                    wc_args = ["-M", f"wordcount={fwc.chapter_counts(e.path)['text']}"]
                except Exception as ex:   # noqa: BLE001
                    problems.append(f"{e.id}: word count failed, not shown ({str(ex)[:100]})")
            r = run(["pandoc", str(e.path), "--defaults", "style/defaults/docx.yaml",
                     "-M", f"commentmode={args.commentmode}", *wc_args, *(["-M", "noabstract=true"] if args.no_abstract else []), "-o", str(target)])
            if r.returncode:
                problems.append(f"{e.id}: docx build failed: {(r.stderr.strip().splitlines() or ['?'])[-1][:200]}")
                continue
            run([sys.executable, f"{_TOOLS}/scripts/export/fix_table_cell_styles.py", str(target)])
            written.append(target)

    print()
    for p in written:
        print(f"  wrote {p.relative_to(ROOT) if p.is_relative_to(ROOT) else p}  ({p.stat().st_size / 1024:,.0f} KB)")
    if problems:
        print("\nCheck:")
        for p in problems:
            print("  -", p)
    print(f"\ncomments in the Word files: {args.commentmode}" + ("" if args.no_snapshot else "; sent versions recorded"))
    return 1 if any("failed" in p for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
