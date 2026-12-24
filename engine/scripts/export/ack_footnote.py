#!/usr/bin/env python3
"""
Turn the acknowledgments note into an UNNUMBERED footnote in a built docx.

style/filters/chapter-header.lua attaches the chapter's `acknowledgments:`
text to the title as an ordinary pandoc footnote whose text starts with the
sentinel "§ACK§" (pandoc cannot write footnotes without a number). This
post-processor finds that note and gives it a custom reference mark ("*")
the way Word itself does for Insert > Footnote > Custom mark: the
reference in the body becomes
    <w:footnoteReference w:customMarkFollows="1" w:id="N"/><w:t>*</w:t>
and the mark inside the note itself becomes a literal "*" run instead of
<w:footnoteRef/>. Word does not count custom-mark notes, so the chapter's
real footnotes keep numbering from 1.

Usage: python3 ack_footnote.py <path.docx> [--mark '*']     (modifies in place)
Called automatically from fix_table_cell_styles.py, which every docx build
already runs. Does nothing when the docx has no such note.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import shutil
import sys
import zipfile
from pathlib import Path

SENTINEL = "§ACK§"
MARK_SIZE_HALF_POINTS = 27     # 13.5pt = 18px: the "*" after the title
MARK_RAISE_HALF_POINTS = 8     # not superscript (that would shrink it to ~8pt); raised 4pt so its top meets the title's cap height


def convert(docx_path: Path, mark: str = "*") -> int:
    with zipfile.ZipFile(docx_path) as z:
        names = z.namelist()
        if "word/footnotes.xml" not in names or "word/document.xml" not in names:
            return 0
        foot = z.read("word/footnotes.xml").decode("utf-8")
        doc = z.read("word/document.xml").decode("utf-8")
    if SENTINEL not in foot:
        return 0

    n = 0
    for m in list(re.finditer(r'<w:footnote\b[^>]*\bw:id="(-?\d+)"[^>]*>.*?</w:footnote>', foot, re.S)):
        if SENTINEL not in m.group(0):
            continue
        fid = m.group(1)
        block = m.group(0)
        # the note's own auto-number: <w:footnoteRef/> or <w:footnoteRef /> (serializers differ)
        new_block, k = re.subn(r"<w:footnoteRef\s*/>", f"<w:t>{mark}</w:t>", block, count=1)
        if not k:
            print(f"warning: footnote {fid} has no <w:footnoteRef/> to replace", file=sys.stderr)
        new_block = re.sub(r"(<w:t(?: [^>]*)?>)\s*" + re.escape(SENTINEL) + r"\s*", r"\1", new_block)
        new_block = new_block.replace(f"<w:t>{SENTINEL}</w:t>", "")
        # sentinel removal leaves "* " + empty run + " ": collapse to one space after the mark
        new_block = re.sub(
            r'(<w:t>' + re.escape(mark) + r'</w:t>\s*</w:r>)(?:\s*<w:r><w:t xml:space="preserve">\s*</w:t></w:r>)+',
            r'\1<w:r><w:t xml:space="preserve"> </w:t></w:r>', new_block, count=1)
        foot = foot.replace(block, new_block, 1)
        ref = re.search(r'<w:footnoteReference\b[^>]*\bw:id="' + fid + r'"[^>]*/>', doc)
        if ref:
            doc = doc.replace(
                ref.group(0),
                f'<w:footnoteReference w:customMarkFollows="1" w:id="{fid}"/><w:t>{mark}</w:t>',
                1,
            )
            doc = re.sub(
                r'(<w:rPr>(?:(?!</w:rPr>).)*?)(</w:rPr>)(<w:footnoteReference w:customMarkFollows="1" w:id="' + fid + r'"/>)',
                lambda mm: mm.group(1) + f'<w:sz w:val="{MARK_SIZE_HALF_POINTS}"/><w:szCs w:val="{MARK_SIZE_HALF_POINTS}"/>'
                + f'<w:vertAlign w:val="baseline"/><w:position w:val="{MARK_RAISE_HALF_POINTS}"/>' + mm.group(2) + mm.group(3),
                doc, count=1, flags=re.S)
            n += 1

    if n:
        tmp = docx_path.with_suffix(".ack.docx")
        with zipfile.ZipFile(docx_path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "word/footnotes.xml":
                    data = foot.encode("utf-8")
                elif item.filename == "word/document.xml":
                    data = doc.encode("utf-8")
                dst.writestr(item, data)
        shutil.move(str(tmp), str(docx_path))
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docx", type=Path)
    ap.add_argument("--mark", default="*")
    args = ap.parse_args()
    n = convert(args.docx, args.mark)
    print(f"{args.docx}: {n} acknowledgments note(s) set to an unnumbered '{args.mark}' footnote", file=sys.stderr)


if __name__ == "__main__":
    main()
