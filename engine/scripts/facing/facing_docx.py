#!/usr/bin/env python3
"""
facing_docx.py --- one facing part as a Word file: a table with a row per paragraph, § | original | translation.

    python3 facing_docx.py --part text/01-prologue [--out build/docx/01-prologue-facing.docx] [--lock left|right|none]

Word cannot set facing pages, so the part goes out as a table a co-translator can work in; facing_import.py brings
the table back, row by row, by the number in the first column. Comments (<!-- REVIEW ... -->) become Word comments
in their cell. Footnotes stay footnotes. Citations stay as their keys ([@key]) so they come back unchanged.

--lock (default: project.yaml facing-lock-left, i.e. left) protects the document so that only the other column
(and the footnotes) can be edited; comments can be added anywhere. Word's Review > Restrict Editing turns it off.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import facing_model as FM  # noqa: E402
from facing_pdf import FROM, style_file  # noqa: E402
import horizontal_rule  # noqa: E402  (scripts/export, on the path through facing_pdf)

NOTE_KEY_RE = re.compile(r"\[\^([^\]\s]+)\]")


def prefix_notes(text: str, pre: str) -> str:
    """[^n1] -> [^L-n1] (and the definition), so the two sides' notes never share a key in one document."""
    return NOTE_KEY_RE.sub(lambda m: f"[^{pre}{m.group(1)}]", text)


def table_markdown(root: Path, part: str, st: dict) -> tuple[str, list]:
    left, right, rows = FM.pair(root, part)
    title = FM.part_title(root, FM.Entry("facing", part))
    out = [f"---\ntitle: {FM.json.dumps(title, ensure_ascii=False)}\n---\n", "::::: facing-table"]
    for r in rows:
        lt = (r.left.text if r.left else "")
        rt = (r.right.text if r.right else "")
        if r.kind == "h":
            lt, rt = (f"**{lt}**" if lt else ""), (f"**{rt}**" if rt else "")
        out.append(f":::: {{.facing-row #{r.id}}}")
        out.append("::: facing-left\n" + prefix_notes(lt, "L-") + "\n:::")
        out.append("::: facing-right\n" + prefix_notes(rt, "R-") + "\n:::")
        out.append("::::")
    out.append(":::::\n")
    return FM.ED_RE.sub(lambda m: f"\u27e6{m.group(1)}\u27e7", "\n\n".join(out)), rows      # an edition's numbers, readable in Word


SETTINGS_AFTER = ("autoFormatOverride", "styleLockTheme", "styleLockQFSet", "defaultTabStop", "autoHyphenation",
                  "consecutiveHyphenLimit", "hyphenationZone", "doNotHyphenateCaps", "showEnvelope", "summaryLength",
                  "clickAndTypeStyle", "defaultTableStyle", "evenAndOddHeaders", "bookFoldRevPrinting",
                  "bookFoldPrinting", "bookFoldPrintingSheets", "drawingGridHorizontalSpacing",
                  "drawingGridVerticalSpacing", "displayHorizontalDrawingGridEvery",
                  "displayVerticalDrawingGridEvery", "doNotUseMarginsForDrawingGridOrigin",
                  "drawingGridHorizontalOrigin", "drawingGridVerticalOrigin", "doNotShadeFormData",
                  "noPunctuationKerning", "characterSpacingControl", "printTwoOnOne", "strictFirstAndLastChars",
                  "noLineBreaksAfter", "noLineBreaksBefore", "savePreviewPicture", "doNotValidateAgainstSchema",
                  "saveInvalidXml", "ignoreMixedContent", "alwaysShowPlaceholderText", "doNotDemarcateInvalidXml",
                  "saveXmlDataOnly", "useXSLTWhenSaving", "saveThroughXslt", "showXMLTags",
                  "alwaysMergeEmptyNamespace", "updateFields", "hdrShapeDefaults", "footnotePr", "endnotePr",
                  "compat", "docVars", "rsids", "mathPr", "attachedSchema", "themeFontLang", "clrSchemeMapping",
                  "doNotIncludeSubdocsInStats", "doNotAutoCompressPictures", "forceUpgrade", "captions",
                  "readModeInkLockDown", "smartTagType", "schemaLibrary", "shapeDefaults", "doNotEmbedSmartTags",
                  "decimalSymbol", "listSeparator")


def _cells(tr: str) -> list[tuple[int, int]]:
    """Spans of the top-level <w:tc> elements of one row."""
    out, i = [], 0
    while True:
        s = tr.find("<w:tc>", i)
        if s < 0:
            s = tr.find("<w:tc ", i)
        if s < 0:
            return out
        depth, j = 0, s
        while True:
            a, b = tr.find("<w:tc", j), tr.find("</w:tc>", j)
            if a != -1 and a < b and tr[a + 5] in "> ":
                depth += 1
                j = a + 5
            else:
                depth -= 1
                j = b + 7
                if depth == 0:
                    break
        out.append((s, j))
        i = j


BORDERS = ('<w:tblBorders>' + "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>'
                                      for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
           + '</w:tblBorders>')


def finish(docx: Path, editable_col: int | None) -> int:
    """Lines around the cells; and with `editable_col` (1 or 2, after the § column), protect the document (comments
    only) except that column's cells and the footnotes. -> how many cells were left editable."""
    with zipfile.ZipFile(docx) as z:
        files = {n: z.read(n) for n in z.namelist()}
    doc = files["word/document.xml"].decode("utf-8")
    doc = re.sub(r"(<w:tblPr>.*?)(<w:tblLayout|<w:tblCellMar|<w:tblLook|</w:tblPr>)",
                 lambda m: m.group(1) + BORDERS + m.group(2) if "<w:tblBorders" not in m.group(1) else m.group(0),
                 doc, flags=re.S)
    files["word/document.xml"] = doc.encode("utf-8")
    if editable_col is None:
        _write(docx, files)
        return 0
    pid = [100]

    def perm(xml_inner: str) -> str:
        pid[0] += 1
        return f'<w:permStart w:id="{pid[0]}" w:edGrp="everyone"/>' + xml_inner + f'<w:permEnd w:id="{pid[0]}"/>'

    n = 0
    out, i = [], 0
    for m in re.finditer(r"<w:tr[ >].*?</w:tr>", doc, re.S):
        tr = m.group(0)
        cells = _cells(tr)
        if len(cells) == 3 and "<w:tblHeader" not in tr:
            s, e = cells[editable_col]
            c = tr[s:e]
            head = re.match(r"<w:tc[^>]*>(?:<w:tcPr>.*?</w:tcPr>|<w:tcPr\s*/>)?", c, re.S)
            body = c[head.end():-len("</w:tc>")]
            if "<w:p" not in body:
                body += "<w:p/>"
            c = c[:head.end()] + perm(body) + "</w:tc>"
            tr = tr[:s] + c + tr[e:]
            n += 1
        out.append(doc[i:m.start()])
        out.append(tr)
        i = m.end()
    out.append(doc[i:])
    files["word/document.xml"] = "".join(out).encode("utf-8")
    if "word/footnotes.xml" in files:                     # translation notes and apparatus stay editable
        fn = files["word/footnotes.xml"].decode("utf-8")

        def fix(m):
            if re.search(r'w:type="(separator|continuationSeparator)"', m.group(1)):
                return m.group(0)
            return m.group(1) + perm(m.group(2)) + "</w:footnote>"
        fn = re.sub(r"(<w:footnote\b[^>]*>)(.*?)</w:footnote>", fix, fn, flags=re.S)
        files["word/footnotes.xml"] = fn.encode("utf-8")
    st = files["word/settings.xml"].decode("utf-8")
    st = re.sub(r"<w:documentProtection\b[^>]*/>", "", st)
    prot = '<w:documentProtection w:edit="comments" w:enforcement="1"/>'
    at = None
    for name in SETTINGS_AFTER:
        k = st.find(f"<w:{name}")
        if k != -1 and (at is None or k < at):
            at = k
    if at is None:
        at = st.rfind("</w:settings>")
    files["word/settings.xml"] = (st[:at] + prot + st[at:]).encode("utf-8")
    _write(docx, files)
    return n


def _write(docx: Path, files: dict) -> None:
    tmp = docx.with_suffix(".tmp.docx")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    tmp.replace(docx)


def build(root: Path, part: str, out: Path, lock_side: str) -> Path:
    st = FM.settings(root)
    md, rows = table_markdown(root, part, st)
    tmp = root / "build" / "facing"
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / (Path(part).name + "-table.md")
    src.write_text(md, encoding="utf-8")
    ref = root / "style" / "reference.docx"
    args = ["pandoc", str(src), "-f", FROM, "-t", "docx", "-o", str(out), "-M", "commentmode=internal",
            "-M", f"facing-left-name={st['left-name']}", "-M", f"facing-right-name={st['right-name']}",
            f"--lua-filter={style_file(root, 'filters/review-comments.lua')}",
            f"--lua-filter={style_file(root, 'filters/facing-docx.lua')}"]
    if ref.exists():
        args.append(f"--reference-doc={ref}")
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(args, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit("pandoc failed:\n" + r.stderr)
    if r.stderr.strip():
        print(r.stderr.strip(), file=sys.stderr)
    horizontal_rule.apply(out)
    finish(out, {"left": 2, "right": 1}.get(lock_side))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=None)
    ap.add_argument("--part", required=True, help="text/01-prologue (or just 01-prologue)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--lock", choices=("left", "right", "none"), default=None)
    a = ap.parse_args()
    root = Path(a.root or os.environ.get("VOLUME_ROOT") or ".").resolve()
    st = FM.settings(root)
    part = a.part if "/" in a.part else f"{st['text']}/{a.part}"
    lf, rf = FM.part_files(root, part, st)
    if not lf.exists() and not rf.exists():
        print(f"No such part: {part} (looked for {lf.name} and {rf.name})")
        return 2
    lock_side = a.lock or ("left" if st["lock-left"] else "none")
    out = Path(a.out) if a.out else root / "build" / "docx" / f"{Path(part).name}-facing.docx"
    out = out if out.is_absolute() else root / out
    build(root, part, out, lock_side)
    print(f"wrote {out.relative_to(root) if out.is_relative_to(root) else out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
