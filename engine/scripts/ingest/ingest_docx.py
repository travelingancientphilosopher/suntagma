#!/usr/bin/env python3
"""
One-time ingest of an author's original .docx (or .pdf, see below) into the pipeline as a
chapter markdown master.

    python3 scripts/ingest/ingest_docx.py --docx path/to/Author_Chapter.docx \\
        --id 08-white-syriac-tradition

This is meant to run ONCE per chapter, at the start of editing. After
that, the generated .docx (from `make docx-internal`) is the only file
the chapter's author or a co-editor should ever edit -- see README.

What it does, beyond a bare `pandoc -t markdown`:
  - NFC-normalizes the text (protects polytonic Greek / Arabic / Syriac /
    Hebrew diacritics from silent corruption in the Word round-trip)
  - merges adjacent same-formatted runs ("**Fragments** **and**
    **Doxography**" -> "**Fragments and Doxography**") -- Word frequently
    splits a single visually-continuous bold/italic phrase into one run
    per word (each with its own w:rPr, often after edits or spell-check),
    and pandoc's docx reader mirrors that run boundary literally instead
    of merging visually-identical adjacent runs
  - extracts any existing Word comments (from earlier rounds with a co-editor or
    a co-author) into `<!-- REVIEW -->` blocks in place, via the same
    logic as `make import` -- these are NOT lost on ingest

If chapters/<id>.md already exists and has YAML frontmatter, that
frontmatter is preserved automatically (only the body is replaced) --
re-ingesting (e.g. to pull in a fresh copy of an author's docx) won't
silently wipe out a title, abstract, or other metadata you've already
filled in. Pass --replace-frontmatter to reset it to the bare
"[fill in]" placeholder instead, for a genuine from-scratch re-ingest.

PDF input (`--docx paper.pdf`, or `make ingest DOCX=paper.pdf`): the text is
reconstructed by scripts/ingest/pdf_to_md.py (needs `pip install pymupdf`) -- see its
docstring for what is and isn't recovered. Notes on what it was unsure about go
in a comment at the top of the chapter. No Word comments or media exist in a PDF.

Media (images, embedded objects) are extracted to
chapters/media/<chapter-id>/.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import json
import os
import re
import subprocess
import unicodedata
from pathlib import Path

from extract_comments import merge_comments_into_text, center_into_text as ec_center

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BASELINES, MEDIA, chapter_path as _chapter_path  # noqa: E402
from project import BIB, make_target  # noqa: E402

# Matches "**word**" or "*word*" pairs separated only by a single space,
# so a run-per-word bold/italic phrase collapses back into one span.
# Applied repeatedly (see merge_adjacent_emphasis) so a chain of N runs
# collapses fully, not just pairwise.
_BOLD_PAIR = re.compile(r"\*\*([^\*\n]+?)\*\* \*\*([^\*\n]+?)\*\*")
_ITALIC_PAIR = re.compile(r"(?<!\*)\*([^\*\n]+?)\* \*([^\*\n]+?)\*(?!\*)")


def highlight_spans_to_md(text: str) -> str:
    """Pandoc's markdown writer renders Word highlighting as `[text]{.mark}`
    (the writer doesn't enable the `mark` extension by default). Rewrite
    those spans to the `==text==` form the chapters use, matching the
    opening bracket by depth so nested brackets (footnote refs, links)
    inside the highlight survive. Neighbouring highlights separated by a
    single space (Word often highlights run-by-run) are merged."""
    marker = "]{.mark}"
    while True:
        end = text.find(marker)
        if end < 0:
            break
        depth, i = 0, end
        start = -1
        while i >= 0:
            c = text[i]
            if (c == "]" or c == "[") and not (i > 0 and text[i - 1] == "\\"):
                depth += 1 if c == "]" else -1
                if depth == 0:
                    start = i
                    break
            i -= 1
        if start < 0:  # unbalanced: leave this one alone, but don't loop forever
            text = text[:end] + "]{.mark-unbalanced}" + text[end + len(marker):]
            continue
        text = text[:start] + "==" + text[start + 1:end] + "==" + text[end + len(marker):]
    text = text.replace("]{.mark-unbalanced}", marker)
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"==([^=\n]+?)== ==([^=\n]+?)==", r"==\1 \2==", text)
    return text


def merge_adjacent_emphasis(text: str) -> str:
    prev = None
    while prev != text:
        prev = text
        text = _BOLD_PAIR.sub(r"**\1 \2**", text)
        text = _ITALIC_PAIR.sub(r"*\1 \2*", text)
    return text


def docx_head(docx: Path) -> dict:
    """What the Word file has in its Title, Subtitle, Author and Abstract styles, as markdown. pandoc takes these
    paragraphs out of the text, so without this they would be lost."""
    import tempfile

    with tempfile.TemporaryDirectory() as t:
        tpl = Path(t) / "head.txt"
        tpl.write_text("$title$\x1e$subtitle$\x1e$for(author)$$author$\x1f$endfor$\x1e$abstract$", encoding="utf-8")
        r = subprocess.run(["pandoc", str(docx), "--track-changes=accept", "--wrap=none", "-s", f"--template={tpl}",
                            "-t", "markdown+smart"], capture_output=True, text=True)
    parts = unicodedata.normalize("NFC", r.stdout).split("\x1e") if r.returncode == 0 else []
    if len(parts) != 4:
        return {}
    line = lambda s: re.sub(r"\s+", " ", re.sub(r"\\\n", " ", s)).strip()  # noqa: E731
    return {"title": line(parts[0]), "subtitle": line(parts[1]),
            "author": [line(a) for a in parts[2].split("\x1f") if line(a)], "abstract": parts[3].strip()}


def _abstract(text: str) -> str:
    return "abstract: |\n" + "".join(f"  {ln}\n" if ln.strip() else "\n" for ln in text.splitlines())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--docx", required=True, type=Path)
    ap.add_argument("--id", required=True, help="chapter id, matching chapters/_toc.yaml")
    ap.add_argument(
        "--keep-frontmatter",
        action="store_true",
        help="deprecated, now the default whenever chapters/<id>.md already has frontmatter -- "
        "kept only so an old command line with this flag still works. See --replace-frontmatter "
        "for the opposite.",
    )
    ap.add_argument(
        "--replace-frontmatter",
        action="store_true",
        help="reset the frontmatter to the bare '[fill in]' placeholder even if "
        "chapters/<id>.md already exists with real metadata filled in -- the opposite of the "
        "default (preserve it). Use for a genuine from-scratch re-ingest.",
    )
    ap.add_argument(
        "--bibliography-docx",
        type=Path,
        default=None,
        help="the author's bibliography when it came as a SEPARATE .docx: appended to the chapter as a "
        "`# Bibliography {.unnumbered}` section (cover-page text and highlighting removed), "
        "so link-citations / --strip-typed-bibliography treat it like any typed bibliography. "
        "For a chapter that is already ingested use scripts/ingest/bibliography_docx.py instead.",
    )
    ap.add_argument(
        "--no-comments",
        action="store_true",
        help="skip extracting existing Word comments from the source docx",
    )
    args = ap.parse_args()

    chapter_path = _chapter_path(args.id)
    media_dir = MEDIA / args.id
    is_pdf = args.docx.suffix.lower() == ".pdf"
    if not is_pdf:
        media_dir.mkdir(parents=True, exist_ok=True)
    pdf_notes: list[str] = []
    if is_pdf:
        # PDF input: footnotes, paragraphs and headings are inferred from the layout
        # (scripts/ingest/pdf_to_md.py); Word comments and media do not exist here.
        from pdf_to_md import pdf_to_markdown

        raw, rep = pdf_to_markdown(str(args.docx))
        pdf_notes = rep.notes
        args.no_comments = True
    else:
        raw = subprocess.run(
            [
                "pandoc",
                str(args.docx),
                "--track-changes=accept",  # ingest as clean text; nothing to track yet
                "--wrap=none",
                # header-only Word tables can't survive the markdown round trip
                # (they re-parse as one merged cell); see the filter's header
                f"--lua-filter={ROOT / 'style' / 'filters' / 'ingest-table-headonly.lua'}",
                f"--extract-media={media_dir}",
                "-t",
                "markdown+smart",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    # NFC-normalize: polytonic Greek and Arabic/Syriac/Hebrew combining
    # sequences are the most likely source of silent diacritic corruption
    # in a Word round-trip, and NFC keeps diffs and searches sane later.
    raw = unicodedata.normalize("NFC", raw)

    raw = merge_adjacent_emphasis(raw)
    raw = highlight_spans_to_md(raw)

    body = raw
    if is_pdf and pdf_notes:
        body = ("<!-- INGESTED FROM PDF -- check these before editing:\n"
                + "\n".join(f"  - {n}" for n in pdf_notes).replace("-->", "-- >") + "\n-->\n\n" + body)

    # paragraphs in Word's Title, Subtitle, Author and Abstract styles are not in the body: they go in the front matter
    head = {} if is_pdf else docx_head(args.docx)
    preserve_frontmatter = chapter_path.exists() and not args.replace_frontmatter
    frontmatter = ""
    if preserve_frontmatter:
        existing = chapter_path.read_text(encoding="utf-8")
        m = re.match(r"^---\n.*?\n---\n", existing, re.DOTALL)
        frontmatter = m.group(0) if m else ""
        if frontmatter and head.get("subtitle") and not re.search(r"(?m)^subtitle:", frontmatter):
            frontmatter = (frontmatter[: frontmatter.rindex("---\n")]
                           + f"subtitle: {json.dumps(head['subtitle'], ensure_ascii=False)}\n---\n")
        if frontmatter and head.get("abstract") and not re.search(r"(?m)^abstract:", frontmatter):
            frontmatter = frontmatter[: frontmatter.rindex("---\n")] + _abstract(head["abstract"]) + "---\n"
    if not frontmatter:
        # Either no existing file, --replace-frontmatter was passed, or the
        # existing file had no parseable frontmatter to preserve.
        frontmatter = (
            "---\n"
            + f"title: {json.dumps(head.get('title') or '[fill in]', ensure_ascii=False)}\n"
            + (f"subtitle: {json.dumps(head['subtitle'], ensure_ascii=False)}\n" if head.get("subtitle") else "")
            + "author:\n"
            + "".join(f'  - name: {json.dumps(n, ensure_ascii=False)}\n    affiliation: "[fill in]"\n    email: "[fill in]"\n'
                      for n in head.get("author") or ["[fill in]"])
            + (_abstract(head["abstract"]) if head.get("abstract") else "") +
            f"bibliography: {BIB.relative_to(ROOT).as_posix()}\n"
            'status: "ingested"\n'
            "---\n"
        )

    if args.bibliography_docx:
        from bibliography_docx import bibliography_markdown

        bib_section, bib_notes = bibliography_markdown(args.bibliography_docx.expanduser())
        body = body.rstrip() + "\n\n" + bib_section
        for n in bib_notes:
            print(f"  bibliography docx: {n}")

    full_text = frontmatter + "\n" + body

    n_centered = 0
    if not is_pdf:
        # centered Word paragraphs ("Scientists" above a table, ...) -> the Centered div
        try:
            full_text, n_centered = ec_center(args.docx, full_text)
        except Exception as exc:  # noqa: BLE001
            print(f"  (could not read paragraph alignment: {exc})")

    n_placed = n_unplaced = n_skipped = 0
    if not args.no_comments:
        full_text, n_placed, n_unplaced, n_skipped = merge_comments_into_text(args.docx, full_text)

    chapter_path.write_text(full_text, encoding="utf-8")
    print(f"wrote {chapter_path}")
    if n_centered:
        print(f"{n_centered} centered paragraph(s) kept, wrapped in ::: {{custom-style=\"Centered\"}}")
    if preserve_frontmatter:
        print("kept the existing YAML frontmatter (title, abstract, etc.) -- only the body was replaced")
    else:
        print("wrote placeholder YAML frontmatter -- fill in title/author/etc. by hand")

    baseline_dir = BASELINES
    baseline_dir.mkdir(exist_ok=True)
    baseline_path = baseline_dir / f"{args.id}.md"
    baseline_path.write_text(full_text, encoding="utf-8")
    print(f"saved baseline snapshot to {baseline_path} (used by `make {make_target('chapter-docx-tracked')}` "
          f"to show tracked changes against this ingest; reset it any time with `make {make_target('baseline', args.id)}`)")

    if is_pdf:
        print("ingested from a PDF: paragraphs, footnotes and headings were inferred from the layout")
        for n in pdf_notes:
            print(f"  note: {n}")
    else:
        print(f"media (if any) extracted to {media_dir}")
    if not args.no_comments:
        print(f"existing Word comments: {n_placed} placed as <!-- REVIEW --> blocks, {n_unplaced} unplaced")
        if n_unplaced:
            print("  (check the 'Unplaced review comments' section at the end of the file)")
    print("Next: open the file and check the frontmatter, headings, and citation")
    print("patterns by hand -- ingest is a starting point, not a finished chapter.")
    print("Then run scripts/bibliography/link_citations.py to match footnote citations against")
    print("your master bibliography (see README).")


if __name__ == "__main__":
    main()
