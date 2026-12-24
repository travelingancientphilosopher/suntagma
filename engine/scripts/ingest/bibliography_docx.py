#!/usr/bin/env python3
"""
Fold an author's SEPARATE bibliography .docx into a chapter that was ingested
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

from the main paper alone.

    python3 scripts/ingest/bibliography_docx.py --docx path/to/Author_Bibliography.docx \\
        --id 17-brown-nietzsche            # dry run: prints what it would append
    python3 scripts/ingest/bibliography_docx.py ... --apply

(`make ingest-bibliography BIBDOCX=<path> CHAPTER=<id> [APPLY=1]`.) For a
chapter you have not ingested yet, `ingest_docx.py --bibliography-docx <path>`
(`make ingest DOCX=... BIBDOCX=... CHAPTER=...`) does the same thing in one go.

What it does: converts the docx the way ingest_docx.py does (pandoc, NFC,
merged emphasis runs), drops the cover-page text that precedes the word
"Bibliography" (title, author, date, "For Cambridge UP ..."), unwraps the
block-quote indentation, removes the author's Word highlighting/underlining
(typographic residue from marking surnames; it would otherwise show up as
==highlights== in the review docx) and any `***` divider lines, and appends

    # Bibliography {.unnumbered}

    <entries, one paragraph each>

to chapters/<id>.md -- the same shape every other ingested chapter has, so
`make link-citations ... PARSEUNMATCHED=1` and `--strip-typed-bibliography`
find it with no further changes. It never re-ingests the main paper, so
frontmatter, edits and REVIEW comments in the chapter are untouched. The same
text is appended to the chapter's tracked-changes baseline (chapters/.baselines/)
so the bibliography does not show up as a tracked insertion; --no-baseline
skips that. Refuses if the chapter already has a bibliography section, unless
--replace. If the chapter ends with an `Unplaced review comments` section, the
bibliography goes just before it.
"""
import argparse
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingest_docx import merge_adjacent_emphasis  # noqa: E402
from parse_bibliography import HEADING_RE, NEXT_HEADING_RE, FOOTNOTE_BLOCK_RE  # noqa: E402

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BASELINES, BIB, chapter_path, make_target  # noqa: E402

_SPAN_RE = re.compile(r"\[((?:[^\[\]]|\\\[|\\\])*)\]\{\.(?:mark|underline)\}")
_DIVIDER_RE = re.compile(r"^(?:\\?\*){3,}$|^-{3,}$|^_{3,}$")
_BIB_TITLE_RE = re.compile(
    r"(?i)^\*{0,2}(?:bibliographical references|bibliography|works cited|references)\*{0,2}:?$"
)
_UNPLACED_RE = re.compile(r"(?im)^#+\s*unplaced review comments\b.*$")


def bibliography_markdown(docx: Path) -> tuple[str, list[str]]:
    """-> (markdown section starting with the `# Bibliography` heading, notes)."""
    notes: list[str] = []
    raw = subprocess.run(
        ["pandoc", str(docx), "--track-changes=accept", "--wrap=none", "-t", "markdown+smart"],
        capture_output=True, text=True, check=True,
    ).stdout
    raw = unicodedata.normalize("NFC", raw)
    raw = merge_adjacent_emphasis(raw)
    prev = None
    while prev != raw:  # drop highlight/underline wrappers, keep their text
        prev = raw
        raw = _SPAN_RE.sub(r"\1", raw)
    raw = re.sub(r"(?m)^> ?", "", raw)  # Word indents come out as block quotes

    paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    start = next((i for i, p in enumerate(paras) if _BIB_TITLE_RE.match(p)), None)
    if start is None:
        notes.append("no paragraph reading 'Bibliography' found; kept the whole document -- check the top")
        start = -1
    else:
        dropped = paras[:start]
        if dropped:
            notes.append(f"dropped {len(dropped)} cover paragraph(s) before the heading: "
                         + " | ".join(d[:50] for d in dropped[:3]) + (" ..." if len(dropped) > 3 else ""))
    entries = []
    for p in paras[start + 1:]:
        if _DIVIDER_RE.match(p):
            notes.append(f"dropped a divider line ({p!r})")
            continue
        p = re.sub(r"\s*\n\s*", " ", p)  # one entry = one line
        if len(p) < 40 and "," not in p and "=" not in p and not p.startswith("*"):
            notes.append(f"dropped a sub-label that is not a reference ({p!r})")
            continue
        m = re.fullmatch(r"\*([^*]+)\*", p)
        if m:  # the whole entry italicized: formatting slip, not a title
            notes.append(f"un-italicized an entry that was italic from start to end ({p[:40]!r}...)")
            p = m.group(1)
        entries.append(p)
    body = "# Bibliography {.unnumbered}\n\n" + "\n\n".join(entries) + "\n"
    return body, notes


def has_bibliography(text: str) -> bool:
    return bool(HEADING_RE.search(text))


def insert_bibliography(text: str, section: str, replace: bool = False) -> str | None:
    """Return text with the section added; None if one is already there (and not replace)."""
    m = HEADING_RE.search(text)
    if m:
        if not replace:
            return None
        # cut from the heading line to the next heading / footnote block / EOF
        line_start = text.rfind("\n", 0, m.start()) + 1
        rest = text[m.end():]
        stops = [s.start() for s in (NEXT_HEADING_RE.search(rest), FOOTNOTE_BLOCK_RE.search(rest)) if s]
        tail = rest[min(stops):] if stops else ""
        return text[:line_start] + section + ("\n" + tail.lstrip("\n") if tail else "")
    u = _UNPLACED_RE.search(text)
    if u:
        return text[: u.start()].rstrip() + "\n\n" + section + "\n" + text[u.start():]
    return text.rstrip() + "\n\n" + section


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--docx", required=True, type=Path, help="the author's separate bibliography .docx")
    ap.add_argument("--id", required=True, help="chapter id (chapters/<id>.md)")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    ap.add_argument("--replace", action="store_true", help="replace an existing bibliography section")
    ap.add_argument("--no-baseline", action="store_true", help="leave chapters/.baselines/<id>.md alone")
    args = ap.parse_args()

    md = chapter_path(args.id)
    base = BASELINES / f"{args.id}.md"
    section, notes = bibliography_markdown(args.docx.expanduser())
    n_entries = section.count("\n\n")
    for n in notes:
        print(f"  note: {n}")
    print(f"{args.docx.name}: {n_entries} bibliography paragraph(s) extracted")

    targets = [md] + ([] if args.no_baseline or not base.exists() else [base])
    for path in targets:
        text = path.read_text(encoding="utf-8")
        new = insert_bibliography(text, section, replace=args.replace)
        if new is None:
            print(f"{path.relative_to(ROOT)}: already has a bibliography section -- left alone (use --replace)")
            if path == md:
                return 1
            continue
        if args.apply:
            path.write_text(new, encoding="utf-8")
            print(f"{path.relative_to(ROOT)}: bibliography appended")
        else:
            print(f"{path.relative_to(ROOT)}: would append the section below (dry run; add --apply)")
    if not args.apply:
        print("\n" + section)
    else:
        print(f"Next: make {make_target('link-citations', args.id)} MASTERBIB={BIB.relative_to(ROOT).as_posix()} PARSEUNMATCHED=1 [APPLY=1]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
