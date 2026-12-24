#!/usr/bin/env python3
"""
Post-process a docx built by pandoc so that EVERY paragraph inside EVERY
table cell uses the "Compact" paragraph style (single-spaced, no indent,
smaller font -- see style/build_reference_docx.py), not just some of them.

Why this is needed: pandoc's docx writer only applies `w:pStyle
w:val="Compact"` to the *first* paragraph of a table cell that contains
several paragraphs (e.g. the chronology table's cells, which stack many
paragraphs to make the staggered Usener/Diels/Arnim timelines read as
"multiple entries" in one cell). Every paragraph after the first in such
a cell is left with no `w:pStyle` at all, which means it silently falls
back to the "Normal" style -- picking up Normal's 1.5-line spacing and
0.63cm first-line indent, exactly the "table cells still look
double/1.5-spaced and indented" symptom. This isn't something a Lua
filter can fix (the writer's own table-cell rendering code decides this
internally, before any filter sees it) -- editing the finished XML
after pandoc runs is the reliable fix.

Usage: python3 fix_table_cell_styles.py <path.docx> [--style NAME]

Modifies the docx in place.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

DOC_XML_PATH = "word/document.xml"


def fix_table_cell_paragraphs(xml: str, style_name: str) -> tuple[str, int]:
    """Within every <w:tbl>...</w:tbl> region, give every <w:p> that has
    no <w:pStyle> a <w:pStyle w:val="{style_name}"/> (creating <w:pPr> if
    the paragraph doesn't have one yet). Paragraphs that already carry
    a pStyle -- e.g. the first paragraph of a cell, which pandoc already
    styles correctly -- are left untouched."""
    changed = 0

    def fix_table(table_match: re.Match) -> str:
        nonlocal changed
        table_xml = table_match.group(0)

        def fix_para(para_match: re.Match) -> str:
            nonlocal changed
            para = para_match.group(0)
            if "<w:pStyle " in para:
                return para
            changed += 1
            style_tag = f'<w:pStyle w:val="{style_name}"/>'
            if "<w:pPr>" in para:
                return para.replace("<w:pPr>", f"<w:pPr>{style_tag}", 1)
            if "<w:pPr/>" in para:
                return para.replace("<w:pPr/>", f"<w:pPr>{style_tag}</w:pPr>", 1)
            # no pPr at all -- insert one right after the opening <w:p ...>
            return re.sub(
                r"(<w:p\b[^>]*>)",
                lambda m: f"{m.group(1)}<w:pPr>{style_tag}</w:pPr>",
                para,
                count=1,
            )

        table_xml = re.sub(r"<w:p\b.*?</w:p>", fix_para, table_xml, flags=re.DOTALL)
        return table_xml

    xml = re.sub(r"<w:tbl>.*?</w:tbl>", fix_table, xml, flags=re.DOTALL)
    return xml, changed


# Uniform, minimal breathing room above and below the text in every table
# cell (twentieths of a point: 40 = 2pt), so rows don't touch.
CELL_MARGIN_TW = 40


def add_cell_margins(xml: str) -> tuple[str, int]:
    """Give every table a <w:tblCellMar> with a small top/bottom margin
    (left/right keep Word's default 0.19cm). Tables that already define
    their own cell margins are left alone."""
    changed = 0

    def fix_tblpr(m: re.Match) -> str:
        nonlocal changed
        pr = m.group(0)
        if "<w:tblCellMar" in pr:
            return pr
        mar = (f'<w:tblCellMar><w:top w:w="{CELL_MARGIN_TW}" w:type="dxa"/>'
               f'<w:left w:w="108" w:type="dxa"/>'
               f'<w:bottom w:w="{CELL_MARGIN_TW}" w:type="dxa"/>'
               f'<w:right w:w="108" w:type="dxa"/></w:tblCellMar>')
        changed += 1
        # schema order: ... tblLayout, tblCellMar, tblLook -- put it before tblLook if there is one
        if "<w:tblLook" in pr:
            return pr.replace("<w:tblLook", mar + "<w:tblLook", 1)
        return pr.replace("</w:tblPr>", mar + "</w:tblPr>", 1)

    xml = re.sub(r"<w:tblPr>.*?</w:tblPr>", fix_tblpr, xml, flags=re.DOTALL)
    return xml, changed


def process(docx_path: Path, style_name: str) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        with zipfile.ZipFile(docx_path) as zf:
            zf.extractall(tmp_path)

        doc_xml_path = tmp_path / DOC_XML_PATH
        if not doc_xml_path.exists():
            raise SystemExit(f"{docx_path}: no {DOC_XML_PATH} found -- not a docx?")

        xml = doc_xml_path.read_text(encoding="utf-8")
        if "<w:tbl>" not in xml:
            return 0  # nothing to do, no tables
        new_xml, changed = fix_table_cell_paragraphs(xml, style_name)
        new_xml, margins = add_cell_margins(new_xml)
        changed += margins
        if changed:
            doc_xml_path.write_text(new_xml, encoding="utf-8")

            # rezip in place, preserving every other member exactly
            fixed_path = docx_path.with_suffix(".fixing.docx")
            with zipfile.ZipFile(docx_path) as src, zipfile.ZipFile(
                fixed_path, "w", zipfile.ZIP_DEFLATED
            ) as dst:
                for item in src.infolist():
                    if item.filename == DOC_XML_PATH:
                        dst.writestr(item, new_xml)
                    else:
                        dst.writestr(item, src.read(item.filename))
            shutil.move(str(fixed_path), str(docx_path))
        return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docx", type=Path)
    ap.add_argument("--style", default="Compact")
    args = ap.parse_args()

    if not args.docx.exists():
        raise SystemExit(f"no such file: {args.docx}")

    changed = process(args.docx, args.style)
    print(f"{args.docx}: restyled {changed} table-cell paragraph(s) to '{args.style}'", file=sys.stderr)

    # Also turn review-comments.lua's adjacent "Reply:" comments into real Word
    # threads (see thread_comments.py). Done here because every docx build already
    # runs this script; a failure must never break the build.
    # ...and the acknowledgments note into an unnumbered footnote (ack_footnote.py).
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import ack_footnote
        n = ack_footnote.convert(args.docx)
        if n:
            print(f"{args.docx}: acknowledgments set as an unnumbered footnote", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"{args.docx}: acknowledgments footnote skipped ({exc})", file=sys.stderr)

    # ...and horizontal rules into plain thin lines (horizontal_rule.py).
    try:
        import horizontal_rule
        n = horizontal_rule.apply(args.docx)
        if n:
            print(f"{args.docx}: {n} horizontal rule(s) redrawn", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"{args.docx}: horizontal rules skipped ({exc})", file=sys.stderr)

    # ...and the running head (author: title) on every page after the first (running_head.py).
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import running_head
        if running_head.apply(args.docx):
            print(f"{args.docx}: running head added", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"{args.docx}: running head skipped ({exc})", file=sys.stderr)

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import thread_comments
        n = thread_comments.thread_docx(args.docx)
        if n:
            print(f"{args.docx}: threaded/resolved {n} comment(s)", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"{args.docx}: comment threading skipped ({exc})", file=sys.stderr)


if __name__ == "__main__":
    main()
