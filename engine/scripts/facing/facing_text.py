#!/usr/bin/env python3
"""
facing_text.py --- a facing translation as running text, for the formats that have no facing pages.

    python3 facing_text.py --to docx --arrange left --out build/docx/book-manuscript.docx
    python3 facing_text.py --to html --arrange table --part text/01-name --from 1 --to-section 22 --out build/html/book.html

--to        docx | odt | epub | html | markdown (or any pandoc Markdown flavor)
--arrange   left      the original, then the translation (Word: each from a new page)
            right     the translation, then the original
            sections  section by section, the original above its translation
            table     side by side (Word and .odt: a table; a web page: two columns, one under the other on a phone)

The whole book follows contents.yaml: one-language chapters, facing parts, the bibliography. The index locorum is left
out, since it gives the PDF's pages and lines. A Word file takes `page:` / `word:` of project.yaml; where that says
nothing it is a manuscript, 12 point and double-spaced (a table: single-spaced). Citations are written out. For the table that goes to a co-translator
and comes back, see facing_docx.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import facing_model as FM  # noqa: E402
from facing_docx import finish, prefix_notes  # noqa: E402
from facing_pdf import ENGINE_STYLE, FROM, PS, cited_keys, pick_part, style_file  # noqa: E402
import horizontal_rule  # noqa: E402  (scripts/export, on the path through facing_pdf)

HERE = Path(__file__).resolve().parent
ARRANGE = ("left", "right", "sections", "table")
HEAD = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*(?:\{[^{}]*\})?[ \t]*$")
PAGE_BREAK = '```{=openxml}\n<w:p><w:r><w:br w:type="page"/></w:r></w:p>\n```'


def headings(text: str, level: int) -> str:
    """The section's own headings at `level` and below (its highest one becomes `level`); 0: bold paragraphs instead."""
    lines, com = text.split("\n"), False
    at = []
    for i, ln in enumerate(lines):
        if not com and HEAD.match(ln):
            at.append(i)
        if "<!--" in ln:
            com = True
        if "-->" in ln:
            com = False
    if not at:
        return text
    top = min(len(HEAD.match(lines[i]).group(1)) for i in at)
    for i in at:
        m = HEAD.match(lines[i])
        lines[i] = f"**{m.group(2)}**\n" if not level else "#" * min(6, len(m.group(1)) - top + level) + " " + m.group(2) + "\n"
    return "\n".join(lines)


def numbered(text: str, rid: str, st: dict) -> str:
    """The section's number in front, unless its heading already has it or numbers are hidden."""
    if st["ids"] == "hidden" or not text.strip():
        return text
    first = next((x for x in re.sub(r"<!--.*?-->", "", text, flags=re.S).split("\n") if x.strip()), "")
    bare = re.sub(r"^[#*\s]+", "", first)
    if re.match(re.escape(rid) + r"(?![\w])", bare):
        return text
    if re.match(r"^(?:[>|#:<]|<!--)", text.lstrip()):
        m = HEAD.match(text.lstrip().split("\n")[0])
        if m:
            return text.lstrip().replace(m.group(1) + " ", f"{m.group(1)} {rid} ", 1)
        return f"**{rid}**\n\n{text}"
    return f"**{rid}** {text.lstrip()}"


def edition(text: str, st: dict) -> str:
    """Another edition's numbers in small brackets, or left out (there is no margin to put them in)."""
    if st["edition"] == "hidden":
        return FM.ed_replace(text, lambda p: "", lambda n: "")
    return FM.ED_RE.sub(lambda m: f"[\\[{m.group(1)}\\]]{{.edition}}", text)


def div(text: str, attrs: str, colons: int = 3) -> str:
    c = ":" * colons
    return f"{c} {{{attrs}}}\n{text}\n{c}"


def part_markdown(root: Path, st: dict, e: FM.Entry, n: int, arrange: str, to: str, first: str, last: str) -> str:
    left, right, rows = FM.pair(root, e.target)
    rows = FM.row_range(rows, first, last)
    out = [f"# {FM.part_title(root, e)} {{#part-{n}}}"]
    lang = {"left": st["left"], "right": st["right"]}
    style = {"left": ' custom-style="Original Text"' if to in ("docx", "odt") else "", "right": ' custom-style="Translation Text"' if to in ("docx", "odt") else ""}

    def side(r: FM.Row, which: str, level: int) -> str:
        b = r.left if which == "left" else r.right
        if not b:
            return ""
        if b.kind == "h":
            return ("#" * level + " " + b.text) if level else f"**{b.text}**"
        t = headings(numbered(b.text, r.id, st), level)
        return edition(prefix_notes(t, f"{which[0].upper()}{n}-"), st).strip()

    def wrap(t: str, which: str, colons: int = 3) -> str:
        return div(t, f".{'original' if which == 'left' else 'translation'} lang={lang[which]}{style[which]}", colons)

    if arrange in ("left", "right"):
        order = ("left", "right") if arrange == "left" else ("right", "left")
        for k, which in enumerate(order):
            if k and to == "docx":
                out.append(PAGE_BREAK)
            out.append(f"## {st[which + '-name']} {{#part-{n}-{which}}}")
            for r in rows:
                t = side(r, which, 3)
                if t:
                    # the first language carries the section's anchor, which links from the commentary go to
                    out.append(div(wrap(t, which), f"#{r.id}", 4) if not k else wrap(t, which))
        return "\n\n".join(out)
    if arrange == "sections":
        for r in rows:
            lt, rt = side(r, "left", 2), side(r, "right", 0)
            both = "\n\n".join(wrap(t, w) for t, w in ((lt, "left"), (rt, "right")) if t)
            if both:
                out.append(div(both, f"#{r.id} .section", 4))
        return "\n\n".join(out)
    word = to in ("docx", "odt")
    body = []
    for r in rows:
        lt, rt = side(r, "left", 0), side(r, "right", 0)
        if word:
            body.append("\n\n".join([f":::::: {{.facing-row #{r.id}}}", div(wrap(lt, "left") if lt else "", ".facing-left", 5),
                                     div(wrap(rt, "right") if rt else "", ".facing-right", 5), "::::::"]))
        else:
            body.append(div(wrap(lt, "left") + "\n\n" + wrap(rt, "right"), f"#{r.id} .side-by-side", 4))
    out.append("\n\n".join(["::::::: {.facing-table}"] + body + [":::::::"]) if word else "\n\n".join(body))
    return "\n\n".join(out)


def chapter_markdown(root: Path, e: FM.Entry, n: int) -> str:
    try:
        text = (root / e.target).read_text(encoding="utf-8")
    except OSError:
        return ""
    m = FM.FM_RE.match(text)
    meta = FM._flat_yaml(m.group(1)) if m else {}
    body = text[m.end():] if m else text
    title = meta.get("title") or Path(e.target).stem.replace("-", " ").capitalize()
    if re.search(r"(?m)^# \S", body):                       # the chapter's title is the level above its own headings
        body = re.sub(r"(?m)^(#{1,5}) (?=\S)", r"#\1 ", body)
    return f"# {title} {{#chapter-{n}}}\n\n" + prefix_notes(body.strip(), f"C{n}-")


def book_markdown(root: Path, st: dict, arrange: str, to: str, part: str = "", first: str = "", last: str = "") -> str:
    entries = FM.read_contents(root)
    if part:
        entries = [pick_part(root, st, entries, part)] + [x for x in entries if x.kind == "generate" and x.target == "bibliography"]
    out, files = [], []
    tmp = root / "build" / "facing"
    tmp.mkdir(parents=True, exist_ok=True)
    for n, e in enumerate(entries, 1):
        if e.kind == "facing":
            out.append(part_markdown(root, st, e, n, arrange, to, first, last))
        elif e.kind == "chapter":
            out.append(chapter_markdown(root, e, n))
    text = "\n\n".join(x for x in out if x)
    if any(e.kind == "generate" and e.target == "bibliography" for e in entries):
        f = tmp / "_cited.md"
        f.write_text(text, encoding="utf-8")
        files.append(f)
        if cited_keys(root, st, files):
            text += "\n\n# Bibliography {#bibliography}\n\n::: {#refs}\n:::"
    title = {"title": st["name"] or root.name, "lang": st["right"]}
    who = [f"{st['left-name']} text edited by {st['left-editor']}" if st["left-editor"] else "", f"Translated by {st['right-editor']}" if st["right-editor"] else ""]
    who = [w for w in who if w]
    if who:
        title["author"] = who
    if first or last:
        title["subtitle"] = f"Section {first}" if first and first == last else f"Sections {first or 'from the first'} to {last or 'the last'}"
    return "---\n" + json.dumps(title, ensure_ascii=False, indent=1) + "\n---\n\n" + text + "\n"


# ------------------------------------------------------------------ Word
def word_reference(root: Path, arrange: str, stem: str) -> Path:
    """The project's reference.docx with its page settings (a manuscript's where it has none) and the two text styles."""
    s = PS.for_output(PS.read(root), "word")
    if arrange != "table":
        s.setdefault("line-spacing", "double")
    s.setdefault("size", "12pt" if arrange != "table" else "11pt")
    src = root / "style" / "reference.docx"
    data = PS.make_reference((src if src.exists() else ENGINE_STYLE / "reference.docx").read_bytes(), s)
    out = root / "build" / "facing" / f"{stem}-reference.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    font, osz = PS._font_ok(s.get("original-font")), PS.points(s.get("original-size"))
    with zipfile.ZipFile(out) as z:
        files = {i.filename: z.read(i.filename) for i in z.infolist()}
    x = files["word/styles.xml"].decode("utf-8")
    for sid, name, f, z in (("OriginalText", "Original Text", font, osz), ("TranslationText", "Translation Text", "", None)):
        if f'w:styleId="{sid}"' in x:
            continue
        rpr = (f'<w:rFonts w:ascii="{f}" w:hAnsi="{f}" w:cs="{f}"/>' if f else "") + (f'<w:sz w:val="{round(z * 2)}"/><w:szCs w:val="{round(z * 2)}"/>' if z else "")
        rpr = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
        x = x.replace("</w:styles>", f'<w:style w:type="paragraph" w:customStyle="1" w:styleId="{sid}"><w:name w:val="{name}"/>'
                      f'<w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:ind w:firstLine="0"/></w:pPr>{rpr}</w:style></w:styles>')
    files["word/styles.xml"] = x.encode("utf-8")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return out


GRID_CSS = """
.side-by-side{display:grid;grid-template-columns:1fr 1fr;gap:0 2.2em;margin:0 0 1.2em}
.side-by-side p:first-child{margin-top:0}
@media (max-width:760px){.side-by-side{grid-template-columns:1fr}}
.section{margin:0 0 1.8em}.section>.original{margin-bottom:.8em}
.edition{font-size:.75em;color:#666}
"""


def build(root: Path, a: argparse.Namespace) -> Path:
    st = FM.settings(root)
    if a.csl:
        st["csl"] = a.csl
    md = book_markdown(root, st, a.arrange, a.to, a.part, a.first, a.last)
    tmp = root / "build" / "facing"
    src = tmp / f"{a.out.stem}-{a.out.suffix.lstrip('.')}-text.md"
    src.write_text(md, encoding="utf-8")
    keep = a.comments == "keep" and a.to == "docx"
    args = [str(src), "-f", FROM, "-t", a.to, "-o", str(a.out), "--standalone", "--wrap=none", "-M", "commentmode=" + ("internal" if keep else "clean")]
    if keep:
        args.append(f"--lua-filter={style_file(root, 'filters/review-comments.lua')}")
    else:
        args.append(f"--lua-filter={ENGINE_STYLE / 'filters' / 'drop-review.lua'}")
    args.append(f"--lua-filter={HERE / 'facing-text.lua'}")
    if a.to in ("docx", "odt") and a.arrange == "table":
        args += ["-M", f"facing-left-name={st['left-name']}", "-M", f"facing-right-name={st['right-name']}",
                 f"--lua-filter={style_file(root, 'filters/facing-docx.lua')}"]
    bib = root / st["bibliography"]
    if bib.exists() and bib.stat().st_size:
        args += ["--citeproc", f"--bibliography={bib}"]
        if st.get("csl") and (root / st["csl"]).exists():
            args.append(f"--csl={root / st['csl']}")
        if "::: {#refs}" not in md:
            args += ["-M", "suppress-bibliography=true"]
    if a.to == "docx":
        args.append(f"--reference-doc={word_reference(root, a.arrange, a.out.stem)}")
    elif a.to == "odt" and (root / "style" / "reference.odt").exists():
        args.append(f"--reference-doc={root / 'style' / 'reference.odt'}")
    elif a.to.startswith("html") or a.to.startswith("epub"):
        grid = tmp / "facing.css"
        grid.write_text(GRID_CSS, encoding="utf-8")
        for c in ([a.css] if a.css else []) + [str(grid)]:
            args += ["--css", c]
        args += ["--reference-location", a.notes]
        if a.toc:
            args += ["--toc", "--toc-depth=2"]
        if a.to.startswith("html"):
            args.append("--embed-resources")
        else:
            args.append(f"--split-level={a.split}")
            if (root / "style" / "cover.jpg").exists():
                args.append(f"--epub-cover-image={root / 'style' / 'cover.jpg'}")
    elif a.template:
        args += ["--template", a.template]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["pandoc", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit("pandoc failed:\n" + r.stderr)
    if r.stderr.strip():
        print(r.stderr.strip(), file=sys.stderr)
    if a.to == "docx":
        horizontal_rule.apply(a.out)
    if a.to == "docx" and a.arrange == "table":
        finish(a.out, None)
    return a.out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=None)
    ap.add_argument("--to", required=True)
    ap.add_argument("--arrange", choices=ARRANGE, default="left")
    ap.add_argument("--part", default="")
    ap.add_argument("--from", dest="first", default="")
    ap.add_argument("--to-section", dest="last", default="")
    ap.add_argument("--csl", default="")
    ap.add_argument("--comments", choices=("remove", "keep"), default="remove")
    ap.add_argument("--css", default="")
    ap.add_argument("--notes", choices=("block", "section", "document"), default="section")
    ap.add_argument("--toc", action="store_true")
    ap.add_argument("--split", choices=("1", "2"), default="1")
    ap.add_argument("--template", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    root = Path(a.root or os.environ.get("VOLUME_ROOT") or ".").resolve()
    if not FM.is_facing(root):
        print("This project is not a facing translation (project.yaml: type: facing).")
        return 2
    if (a.first or a.last) and not a.part:
        print("--from and --to-section need --part.")
        return 2
    a.out = Path(a.out) if Path(a.out).is_absolute() else root / a.out
    try:
        build(root, a)
    except ValueError as ex:
        print(ex)
        return 2
    print(f"wrote {a.out.relative_to(root) if a.out.is_relative_to(root) else a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
