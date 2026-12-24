#!/usr/bin/env python3
"""
Build style/reference.docx from pandoc's own default reference doc.

Run this whenever the house style changes (font, spacing, heading looks).
It is checked in as a script, not just a binary, so the styling is
reviewable and reproducible:

    pandoc -o style/_base.docx --print-default-data-file reference.docx
    python3 style/build_reference_docx.py

This is a *reasonable working default* (Times New Roman, double-spaced,
footnotes, 2.5cm margins) -- adjust to whatever CUP's actual style sheet
specifies once you have it, then rerun.
"""
import subprocess
from pathlib import Path

from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_LINE_SPACING
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.style import WD_STYLE_TYPE

HERE = Path(__file__).parent
BASE = HERE / "_base.docx"
OUT = HERE / "reference.docx"

BODY_FONT = "Times New Roman"
BODY_SIZE = Pt(12)
FOOTNOTE_SIZE = Pt(10)
PAGE_NUMBER_SIZE = Pt(10)
TABLE_SIZE = Pt(11)


def add_page_number_footer(doc):
    """Centered "N" page-number field in the footer of every section --
    a real Word PAGE field (updates automatically), not typed-in text."""
    for section in doc.sections:
        section.footer.is_linked_to_previous = False
        footer = section.footer
        paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        for run in list(paragraph.runs):
            run.clear()
        paragraph.text = ""
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER

        run = paragraph.add_run()
        run.font.name = BODY_FONT
        run.font.size = PAGE_NUMBER_SIZE

        fld_begin = OxmlElement("w:fldChar")
        fld_begin.set(qn("w:fldCharType"), "begin")
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = "PAGE"
        fld_end = OxmlElement("w:fldChar")
        fld_end.set(qn("w:fldCharType"), "end")
        run._r.append(fld_begin)
        run._r.append(instr)
        run._r.append(fld_end)


def black_links(styles):
    """Links in the color of the text, as in the PDF."""
    color = next(s for s in styles if s.name == "Hyperlink").font.color
    color.rgb = RGBColor(0x00, 0x00, 0x00)
    for k in ("themeColor", "themeTint", "themeShade"):
        color._element.rPr.find(qn("w:color")).attrib.pop(qn("w:" + k), None)


def contents_styles(styles):
    """TOC 1-3: the lines of a `::: {#contents}` block (style/filters/contents.lua), under Word's own names."""
    for n in (1, 2, 3):
        style = next((s for s in styles if s.name.lower() == f"toc {n}"), None)
        if style is None:
            style = styles.add_style(f"TOC {n}", WD_STYLE_TYPE.PARAGRAPH)
            style.base_style = next(s for s in styles if s.name == "Normal")
        pf = style.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.first_line_indent = Cm(0)
        pf.left_indent = Cm(0.8 * (n - 1))
        pf.space_before = Pt(4 if n == 1 else 0)
        pf.space_after = Pt(3)


def main():
    subprocess.run(
        ["pandoc", "-o", str(BASE), "--print-default-data-file", "reference.docx"],
        check=True,
    )
    doc = Document(str(BASE))

    # Page setup: CUP-ish trim allowance, generous margins for reviewer comments.
    for section in doc.sections:
        section.top_margin = Cm(2.5)
        section.bottom_margin = Cm(2.5)
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(2.5)

    # Page numbers: centered in the footer of every page.
    add_page_number_footer(doc)

    styles = doc.styles

    def get_style(style_name):
        # NB: styles[name] goes through python-docx's BabelFish UI-name
        # translation, which mangles pandoc's own "Heading 1" etc. spelling
        # (expects lowercase "heading 1"). Look up by literal .name instead.
        for s in styles:
            if s.name == style_name:
                return s
        return None

    BLACK = RGBColor(0x00, 0x00, 0x00)
    MUTED = RGBColor(0x40, 0x40, 0x40)

    def set_font(style_name, font_name, size, bold=None, italic=None, color=BLACK):
        style = get_style(style_name)
        if style is None:
            return
        font = style.font
        font.name = font_name
        font.size = size
        if bold is not None:
            font.bold = bold
        if italic is not None:
            font.italic = italic
        if color is not None:
            font.color.rgb = color

    # Body text: 1.5-spaced Times New Roman, standard for review manuscripts.
    set_font("Normal", BODY_FONT, BODY_SIZE)
    normal_pf = styles["Normal"].paragraph_format
    normal_pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    normal_pf.space_after = Pt(0)
    normal_pf.first_line_indent = Cm(0.63)

    # pandoc's docx writer puts ordinary running paragraphs on "Body Text",
    # not "Normal" -- it inherits Normal's font/spacing/indent, but pandoc's
    # own default reference doc additionally gives it an explicit 9pt
    # before/after paragraph spacing (on top of the 1.5 line spacing), which
    # reads as a visible extra gap between paragraphs. Zero that out here;
    # the indent is repeated here (see below).
    body_text = get_style("Body Text")
    if body_text is not None:
        pf = body_text.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.first_line_indent = Cm(0.63)   # written here too: Word does not always inherit it from Normal

    # "First Paragraph" -- the paragraph immediately following a heading --
    # gets no first-line indent, the standard typographic convention (only
    # *subsequent* paragraphs in a section are indented). Pandoc's writer
    # doesn't apply this style to plain running prose on its own; see
    # style/filters/first-paragraph.lua, which assigns it (docx only) to
    # the first Para after every Header.
    first_para = get_style("First Paragraph")
    if first_para is not None:
        pf = first_para.paragraph_format
        pf.first_line_indent = Cm(0)
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)

    # "After Quote" -- the paragraph immediately following a block
    # quotation (or a list-style passage handled by blockquote-indent.lua)
    # also gets no first-line indent, same convention as "First Paragraph",
    # but with a bit of extra space above it: unlike a heading, a quote
    # doesn't already carry its own space-after, so without this the next
    # paragraph reads as running straight into the quote. See
    # style/filters/first-paragraph.lua, which assigns this style.
    after_quote = get_style("After Quote")
    if after_quote is None:
        after_quote = styles.add_style("After Quote", WD_STYLE_TYPE.PARAGRAPH)
        after_quote.base_style = get_style("Body Text")
    set_font("After Quote", BODY_FONT, BODY_SIZE)
    pf = after_quote.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(12)
    pf.space_after = Pt(0)

    # "After Table" -- the paragraph immediately following a table: flush
    # left (same convention as "First Paragraph") with a gap above, so body
    # text no longer runs up against the table's last row. Assigned by
    # style/filters/first-paragraph.lua.
    after_table = get_style("After Table")
    if after_table is None:
        after_table = styles.add_style("After Table", WD_STYLE_TYPE.PARAGRAPH)
        after_table.base_style = get_style("Body Text")
    set_font("After Table", BODY_FONT, BODY_SIZE)
    pf = after_table.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(14)
    pf.space_after = Pt(0)

    # "Centered" -- a centered, unindented paragraph (a label such as
    # "Scientists" above a table, a dedication, a displayed line). In the
    # markdown: ::: {custom-style="Centered"} ... ::: around the paragraph.
    # `make ingest` / `make import` set this up from centered Word paragraphs.
    centered = get_style("Centered")
    if centered is None:
        centered = styles.add_style("Centered", WD_STYLE_TYPE.PARAGRAPH)
        centered.base_style = get_style("Body Text")
    set_font("Centered", BODY_FONT, BODY_SIZE)
    pf = centered.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
    pf.first_line_indent = Cm(0)
    pf.left_indent = Cm(0)
    pf.space_before = Pt(6)
    pf.space_after = Pt(6)

    # Table cell text: single-spaced, no first-line indent, smaller than
    # body text, no extra paragraph spacing -- "Compact" otherwise
    # inherits double-spacing and the 0.63cm indent through Body Text ->
    # Normal, which is wrong for a dense table like the chronology
    # appendix. NOTE: pandoc's docx writer only applies this style to the
    # *first* paragraph of a multi-paragraph table cell -- every build
    # target also runs scripts/export/fix_table_cell_styles.py on its output to
    # apply it to the rest (see that script's docstring for why this
    # can't be done from here or from a Lua filter).
    compact = get_style("Compact")
    if compact is not None:
        set_font("Compact", BODY_FONT, TABLE_SIZE)
        pf = compact.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.first_line_indent = Cm(0)
        pf.left_indent = Cm(0)
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)

    # Headings: same family, distinguished by size/weight, not by color or a
    # different typeface -- keeps the plain-manuscript look reviewers expect.
    set_font("Heading 1", BODY_FONT, Pt(16), bold=True)
    set_font("Heading 2", BODY_FONT, Pt(14), bold=True)
    set_font("Heading 3", BODY_FONT, Pt(12), bold=True, italic=True)
    for level in ("Heading 1", "Heading 2", "Heading 3"):
        style = get_style(level)
        if style is not None:
            pf = style.paragraph_format
            pf.space_before = Pt(18)
            pf.space_after = Pt(6)
            pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
            pf.first_line_indent = Cm(0)

    # Title (chapter title page use)
    set_font("Title", BODY_FONT, Pt(20), bold=True)
    title_style = get_style("Title")
    if title_style is not None:
        pf = title_style.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pf.space_after = Pt(2)          # title -> subtitle (the subtitle has no space before)
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.first_line_indent = Cm(0)

    # Subtitle bases on Title, so it picks up the indent fix above through
    # inheritance -- but set it explicitly too in case Title's override
    # ever changes independently.
    subtitle_style = get_style("Subtitle")
    if subtitle_style is not None:
        subtitle_style.paragraph_format.first_line_indent = Cm(0)
        subtitle_style.paragraph_format.space_before = Pt(0)

    author_style = get_style("Author")
    if author_style is not None:
        set_font("Author", BODY_FONT, Pt(13), italic=True)
        pf = author_style.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pf.space_after = Pt(2)          # author name -> affiliation (and between affiliation lines)
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE

    # "Affiliation": the LAST affiliation line, 6pt above the "Chapter N" line (chapter-header.lua)
    aff_style = get_style("Affiliation")
    if aff_style is None:
        aff_style = styles.add_style("Affiliation", WD_STYLE_TYPE.PARAGRAPH)
        aff_style.base_style = get_style("Author")
    pf = aff_style.paragraph_format
    pf.space_after = Pt(6)

    # "Chapter <N> · Part <title>" line, inserted by
    # style/filters/chapter-header.lua right under title/author.
    chapter_meta = get_style("Chapter Meta")
    if chapter_meta is None:
        chapter_meta = styles.add_style("Chapter Meta", WD_STYLE_TYPE.PARAGRAPH)
        chapter_meta.base_style = get_style("Normal")
    set_font("Chapter Meta", BODY_FONT, Pt(11), italic=True, color=MUTED)
    pf = chapter_meta.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(0)
    pf.space_after = Pt(16)

    # Abstract: same body font/size family as the rest of the chapter,
    # not pandoc's default reference-doc font, so it reads as part of
    # the same document rather than a mismatched insert.
    abstract_title = get_style("Abstract Title")
    if abstract_title is None:
        abstract_title = styles.add_style("Abstract Title", WD_STYLE_TYPE.PARAGRAPH)
        abstract_title.base_style = get_style("Normal")
    set_font("Abstract Title", BODY_FONT, Pt(12))
    pf = abstract_title.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE   # 1.5 lines between "Abstract:" and the text
    pf.space_before = Pt(8)
    pf.space_after = Pt(0)
    pf.first_line_indent = Cm(0)
    pf.keep_with_next = True
    abstract_style = get_style("Abstract")
    if abstract_style is None:
        abstract_style = styles.add_style("Abstract", WD_STYLE_TYPE.PARAGRAPH)
        abstract_style.base_style = get_style("Normal")
    set_font("Abstract", BODY_FONT, Pt(11), italic=True)
    pf = abstract_style.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    pf.left_indent = Cm(1.5)
    pf.right_indent = Cm(1.5)
    pf.first_line_indent = Cm(0)
    pf.space_before = Pt(0)
    pf.keep_with_next = False
    pf.space_after = Pt(18)

    # Block quotations: single-spaced, indented, no first-line indent.
    block_text = get_style("Block Text")
    if block_text is not None:
        set_font("Block Text", BODY_FONT, Pt(11))
        pf = block_text.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.left_indent = Cm(1.0)
        pf.first_line_indent = Cm(0)
        pf.space_before = Pt(6)
        pf.space_after = Pt(6)
    quote = get_style("Quote")
    if quote is not None:
        set_font("Quote", BODY_FONT, Pt(11), italic=False)
        pf = quote.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.left_indent = Cm(1.0)
        pf.first_line_indent = Cm(0)

    # Footnotes: smaller, single-spaced -- CUP houses citations in footnotes
    # under the Harvard-with-footnotes variant; keep them unobtrusive.
    for name in ("Footnote Text", "Footnote Reference"):
        style = get_style(name)
        if style is not None:
            set_font(name, BODY_FONT, FOOTNOTE_SIZE)
            if name == "Footnote Text":
                pf = style.paragraph_format
                pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
                pf.first_line_indent = Cm(0)

    # Nested outline/structure lists -- e.g. an edition's table of contents
    # quoted in running prose (Usener's "(1) Works of Epicurus...", Arnim's
    # "Testimonies... / Fragments... / Pars I. Logica..."), where the source
    # has a genuine two-level hierarchy but isn't a bullet/numbered list in
    # our sense (the numbering, where present, is the *author's own*, typed
    # as literal text). Applied via ::: {custom-style="List Level 1"} and
    # ::: {custom-style="List Level 2"} fenced divs around one paragraph per
    # entry -- NOT pandoc's LineBlock (`| `) syntax, whose leading-whitespace
    # nesting only ever becomes literal preserved space characters within a
    # single run, and NOT nested blockquotes (`>`, `> >`), which all collapse
    # onto the same "Block Text" style regardless of nesting depth. Real
    # separate paragraphs with their own style is the only way to get a
    # genuine escalating left-indent per level in the docx output.
    for style_name, indent in (("List Level 1", 0.5), ("List Level 2", 1.5)):
        style = get_style(style_name)
        if style is None:
            style = styles.add_style(style_name, WD_STYLE_TYPE.PARAGRAPH)
            style.base_style = get_style("Normal")
        set_font(style_name, BODY_FONT, BODY_SIZE)
        pf = style.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
        pf.first_line_indent = Cm(0)
        pf.left_indent = Cm(indent)
        pf.space_before = Pt(0)
        pf.space_after = Pt(4)

    # Bibliography / references: hanging indent, single-spaced, 4pt between entries.
    biblio = get_style("Bibliography")
    if biblio is None:
        biblio = styles.add_style("Bibliography", WD_STYLE_TYPE.PARAGRAPH)
        biblio.base_style = get_style("Normal")
    set_font("Bibliography", BODY_FONT, BODY_SIZE)
    pf = biblio.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
    pf.first_line_indent = Cm(-0.63)
    pf.left_indent = Cm(0.63)
    pf.space_before = Pt(0)
    pf.space_after = Pt(4)             # 4pt between entries

    contents_styles(styles)
    black_links(styles)

    doc.save(str(OUT))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
