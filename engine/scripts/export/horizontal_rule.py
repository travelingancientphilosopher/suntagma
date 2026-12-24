"""
A horizontal rule (`---` in the markdown) in a finished Word file: a thin line from margin to margin.

pandoc writes a rule as a drawn shape (<v:rect o:hr="t">). LibreOffice, which makes the app's preview of a Word file,
draws that as a hollow bar that starts at the paragraph's first-line indent and runs past the right margin. An empty
paragraph with a line under it looks the same everywhere, keeps to the text's margins, and pandoc reads it back as a rule.

Called from fix_table_cell_styles.py, which every docx build already runs, and from the facing translation's builds.
"""
import re
import shutil
import sys
import zipfile
from pathlib import Path

DOC = "word/document.xml"
SHAPE = re.compile(r'<w:p>\s*<w:r>\s*<w:pict>\s*<v:rect\b[^>]*\bo:hr="t"[^>]*/>\s*</w:pict>\s*</w:r>\s*</w:p>')
# half a point thick, like the PDF's; no first-line indent (Normal has one)
LINE = ('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="4" w:space="1" w:color="auto"/></w:pBdr>'
        '<w:spacing w:before="0" w:after="240" w:line="240" w:lineRule="auto"/>'
        '<w:ind w:left="0" w:right="0" w:firstLine="0"/></w:pPr></w:p>')


def apply(docx_path: Path) -> int:
    """Redraw the file's rules in place; how many there were."""
    docx_path = Path(docx_path)
    with zipfile.ZipFile(docx_path) as src:
        xml, n = SHAPE.subn(LINE, src.read(DOC).decode("utf-8"))
        if not n:
            return 0
        tmp = docx_path.with_suffix(".hr.docx")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                dst.writestr(item, xml.encode("utf-8") if item.filename == DOC else src.read(item.filename))
    shutil.move(str(tmp), str(docx_path))
    return n


if __name__ == "__main__":
    print(f"{sys.argv[1]}: {apply(Path(sys.argv[1]))} horizontal rule(s)", file=sys.stderr)
