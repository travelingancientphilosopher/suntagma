#!/usr/bin/env python3
"""
Give a built chapter docx a RUNNING HEAD ("Hale: Philosophical Strangers") on every page but the first.

style/filters/chapter-header.lua cannot write a header (pandoc takes headers from reference.docx, which is the
same for every chapter), so it passes the text in the docx's "Subject" property, as "§RUNHEAD§<text>". This
post-processor, run by fix_table_cell_styles.py after every docx build, reads it, removes it from the properties
again, and adds to the document:
  * a default header with the text (10pt, centered),
  * an empty first-page header and a first-page footer identical to the default one (the page number stays on
    page 1), switched on with <w:titlePg/>.
Does nothing when the docx carries no such sentinel.
Usage: python3 running_head.py <path.docx>     (modifies in place)
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
import shutil
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

SENTINEL = "§RUNHEAD§"
PLACE = "§RHPLACE§"                 # filters/running-head.lua: "§RHPLACE§left§" in front of the description
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
CT = "application/vnd.openxmlformats-officedocument.wordprocessingml."


def _header_xml(ns_open: str, text: str | None, place: str = "center") -> str:
    if text is None:
        body = '<w:p><w:pPr><w:ind w:firstLine="0"/></w:pPr></w:p>'
    else:
        body = ('<w:p><w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:firstLine="0"/>'
                f'<w:jc w:val="{place}"/></w:pPr><w:r><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/><w:sz w:val="20"/><w:szCs w:val="20"/></w:rPr>'
                f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')
    return f"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n{ns_open}{body}</w:hdr>"


def title_gap(docx_path: Path, after_twips: int = 160) -> int:
    """A title with NO subtitle gets 8pt below it (with a subtitle the gap is the Title style's 2pt)."""
    with zipfile.ZipFile(docx_path) as z:
        if "word/document.xml" not in z.namelist():
            return 0
        doc = z.read("word/document.xml").decode("utf-8")
    pat = re.compile(r'(<w:p>\s*<w:pPr>\s*<w:pStyle w:val="Title"\s*/>)(\s*</w:pPr>(?:(?!</w:p>).)*</w:p>)(\s*<w:p>\s*<w:pPr>\s*<w:pStyle w:val=")([^"]+)', re.S)
    m = pat.search(doc)
    if not m or m.group(4) == "Subtitle":
        return 0
    new = m.group(1) + f'<w:spacing w:after="{after_twips}"/>' + m.group(2) + m.group(3) + m.group(4)
    doc = doc[:m.start()] + new + doc[m.end():]
    tmp = docx_path.with_suffix(".tg.docx")
    with zipfile.ZipFile(docx_path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            dst.writestr(item, doc.encode("utf-8") if item.filename == "word/document.xml" else src.read(item.filename))
    shutil.move(str(tmp), str(docx_path))
    return 1


def apply(docx_path: Path) -> int:
    title_gap(docx_path)
    with zipfile.ZipFile(docx_path) as z:
        files = {n: z.read(n) for n in z.namelist()}
        infos = {i.filename: i for i in z.infolist()}
    core = files.get("docProps/core.xml", b"").decode("utf-8")
    m = re.search(r"<dc:subject>\s*" + re.escape(SENTINEL) + r"(.*?)</dc:subject>", core, re.S)
    if not m:
        return 0
    from html import unescape
    text = re.sub(r"[\u00a0\u2007\u2009\u202f\u200b]+", " ", unescape(m.group(1))).strip()   # nbsp etc. show as a box in the header font
    core = core.replace(m.group(0), "")
    pm = re.search(re.escape(PLACE) + r"(left|right)§", core)
    place = pm.group(1) if pm else "center"
    if pm:
        core = core.replace(pm.group(0), "").replace("<dc:description></dc:description>", "")
    files["docProps/core.xml"] = core.encode("utf-8")
    doc = files["word/document.xml"].decode("utf-8")
    rels = files["word/_rels/document.xml.rels"].decode("utf-8")
    ctypes = files["[Content_Types].xml"].decode("utf-8")
    sect = list(re.finditer(r"<w:sectPr\b[^>]*>.*?</w:sectPr>", doc, re.S))
    if not sect or "w:titlePg" in sect[-1].group(0):
        return 0
    sp = sect[-1].group(0)
    fm = re.search(r'<w:footerReference\b[^>]*w:type="default"[^>]*/>', sp)
    rid_foot = re.search(r'r:id="([^"]+)"', fm.group(0)).group(1) if fm else None
    foot_part = None
    if rid_foot:
        rm = re.search(r'<Relationship\b[^>]*Id="' + re.escape(rid_foot) + r'"[^>]*/>', rels)
        if rm:
            t = re.search(r'Target="([^"]+)"', rm.group(0))
            foot_part = "word/" + t.group(1) if t else None

    # a namespace-complete <w:hdr> opening tag, borrowed from the footer
    ns_open = None
    if foot_part and foot_part in files:
        fo = re.search(r"<w:ftr\b[^>]*>", files[foot_part].decode("utf-8"))
        if fo:
            ns_open = "<w:hdr" + fo.group(0)[len("<w:ftr"):]
    if ns_open is None:
        ns_open = ('<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">')
    ids = [int(x) for x in re.findall(r'Id="rId(\d+)"', rels)]
    nxt = max(ids or [0]) + 1
    new_parts = {"word/header_run1.xml": ("header", text), "word/header_run2.xml": ("header", None)}
    refs = {}
    add_rels, add_ct = "", ""
    for name, (kind, t) in new_parts.items():
        files[name] = _header_xml(ns_open, t, place).encode("utf-8")
        rid = f"rId{nxt}"; nxt += 1
        refs[name] = rid
        add_rels += f'<Relationship Id="{rid}" Type="{REL}header" Target="{name[5:]}"/>'
        add_ct += f'<Override PartName="/{name}" ContentType="{CT}header+xml"/>'
    first_foot_ref = ""
    if foot_part and foot_part in files:
        name = "word/footer_run1.xml"
        files[name] = files[foot_part]
        rid = f"rId{nxt}"; nxt += 1
        add_rels += f'<Relationship Id="{rid}" Type="{REL}footer" Target="footer_run1.xml"/>'
        add_ct += f'<Override PartName="/{name}" ContentType="{CT}footer+xml"/>'
        first_foot_ref = f'<w:footerReference w:type="first" r:id="{rid}"/>'
    head_refs = (f'<w:headerReference w:type="default" r:id="{refs["word/header_run1.xml"]}"/>'
                 f'<w:headerReference w:type="first" r:id="{refs["word/header_run2.xml"]}"/>' + first_foot_ref)
    new_sp = re.sub(r"(<w:sectPr\b[^>]*>)", lambda mm: mm.group(1) + head_refs, sp, count=1)
    # <w:titlePg/> goes after pgMar/pgSz/cols ... and before textDirection/bidi/rtlGutter/docGrid
    m2 = re.search(r"<w:(textDirection|bidi|rtlGutter|docGrid)\b", new_sp)
    tp = "<w:titlePg/>"
    new_sp = new_sp[:m2.start()] + tp + new_sp[m2.start():] if m2 else new_sp.replace("</w:sectPr>", tp + "</w:sectPr>")
    doc = doc[:sect[-1].start()] + new_sp + doc[sect[-1].end():]
    files["word/document.xml"] = doc.encode("utf-8")
    files["word/_rels/document.xml.rels"] = rels.replace("</Relationships>", add_rels + "</Relationships>").encode("utf-8")
    files["[Content_Types].xml"] = ctypes.replace("</Types>", add_ct + "</Types>").encode("utf-8")
    tmp = docx_path.with_suffix(".rh.docx")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        order = [n for n in infos] + [n for n in files if n not in infos]
        for n in order:
            dst.writestr(infos[n] if n in infos else n, files[n])
    shutil.move(str(tmp), str(docx_path))
    return 1


if __name__ == "__main__":
    n = apply(Path(sys.argv[1]))
    print(f"{sys.argv[1]}: running head {'added' if n else 'not needed'}", file=sys.stderr)
