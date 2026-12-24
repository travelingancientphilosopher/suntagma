"""looks.py --- "Choose a look": ready-made layouts for the PDF and the Word file, each shown as a preview of the
project's own text, plus the template files of one's own (templates.py).

A look is a pair of files the existing template settings already understand:
  style/templates/look-<id>.tex    added to the PDF preamble, after the house style's style/preamble.tex
  style/templates/look-<id>.docx   the Word reference file (styles, page size, margins)
Choosing a look writes both into the project (so co-editors who sync get them) and sets `pdf-template` and
`docx-reference` for the whole project or one chapter. "The house style" clears both.

The Word file is made here from the app's default reference.docx (engine/style-default/), with its fonts, sizes,
spacing and page set-up changed: standard library only (zipfile and a few XML substitutions).

The press looks are approximations of a typical book page from that press (trim size, type size, spacing), so a text
can be read at about the right length and density. They are not the presses' own templates: for a submission, use the
template the press sends, added under "Your own templates".

A preview is the first page of the chapter's opening (about 900 words), set with the look: pandoc and XeLaTeX, then
the page as a picture (pdfpic.py). Previews are kept in build/looks/.

Routes (server.py):  GET /looks?chapter=   GET /looks/img?id=&chapter=   POST /looks/preview   POST /looks/use
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shlex
import sys
import zipfile
from pathlib import Path

import paths as P
import wording as WD

ENGINE = Path(__file__).resolve().parent / "engine" / "style-default"
VERSION = "1"            # bump when a look's files change, so previews are made again

# page and margins in cm; Word: font, size (pt), line (240 = single, 360 = 1.5), first-line indent (cm), space after (pt)
LOOKS = [
    {"id": "house", "title": "Default", "blurb": "The project’s own layout in style/: what it uses when nothing else is chosen.",
     "tex": None, "docx": None},
    {"id": "preprint", "title": "Preprint", "blurb": "A4, Libertinus, block paragraphs with space between, small-capital headings: "
     "the look of a paper posted for discussion.",
     "tex": r"""\geometry{a4paper,top=2.4cm,bottom=2.6cm,left=2.2cm,right=2.2cm}
\IfFontExistsTF{Libertinus Serif}{\setmainfont{Libertinus Serif}[Ligatures=TeX]}{}
\usepackage{setspace}\setstretch{1.04}
\AtBeginDocument{\setlength{\parindent}{0pt}\setlength{\parskip}{0.55em plus 0.15em}}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\large\scshape}{\thesection}{0.9em}{}
\titleformat{\subsection}{\normalfont\normalsize\scshape}{\thesubsection}{0.9em}{}
\titleformat{\subsubsection}{\normalfont\normalsize\itshape}{\thesubsubsection}{0.9em}{}
\titlespacing*{\section}{0pt}{1.6em}{0.6em}
\titlespacing*{\subsection}{0pt}{1.2em}{0.4em}
""",
     "docx": {"font": "Palatino Linotype", "size": 10.5, "line": 264, "indent": 0, "after": 6, "page": (21.0, 29.7),
              "margins": (2.4, 2.6, 2.2, 2.2), "caps": True}},
    {"id": "journal", "title": "Compact journal article", "blurb": "A4, Times-like type at 10 point, single-spaced, indented paragraphs: "
     "close to how a journal sets an article.",
     "tex": r"""\geometry{a4paper,top=2.2cm,bottom=2.4cm,left=2.4cm,right=2.4cm}
\IfFontExistsTF{TeX Gyre Termes}{\setmainfont{TeX Gyre Termes}[Ligatures=TeX]}{}
\AtBeginDocument{\fontsize{10}{12.4}\selectfont\renewcommand\normalsize{\fontsize{10}{12.4}\selectfont}\setlength{\parindent}{1em}}
\usepackage{setspace}\setstretch{1}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\normalsize\bfseries}{\thesection}{0.7em}{}
\titleformat{\subsection}{\normalfont\normalsize\bfseries\itshape}{\thesubsection}{0.7em}{}
\titleformat{\subsubsection}{\normalfont\normalsize\itshape}{\thesubsubsection}{0.7em}{}
""",
     "docx": {"font": "Times New Roman", "size": 10, "line": 240, "indent": 0.5, "after": 0, "page": (21.0, 29.7),
              "margins": (2.2, 2.4, 2.4, 2.4)}},
    {"id": "book", "title": "Book chapter", "blurb": "A 156 × 234 mm book page in Garamond, generous leading, quiet italic headings.",
     "tex": r"""\geometry{paperwidth=156mm,paperheight=234mm,top=20mm,bottom=24mm,inner=19mm,outer=19mm}
\IfFontExistsTF{EB Garamond}{\setmainfont{EB Garamond}[Ligatures=TeX,Numbers=OldStyle]}{}
\AtBeginDocument{\fontsize{10.5}{13.6}\selectfont\renewcommand\normalsize{\fontsize{10.5}{13.6}\selectfont}\setlength{\parindent}{1.2em}}
\usepackage{setspace}\setstretch{1}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\large\itshape}{\thesection}{0.8em}{}
\titleformat{\subsection}{\normalfont\normalsize\itshape}{\thesubsection}{0.8em}{}
""",
     "docx": {"font": "Garamond", "size": 11, "line": 276, "indent": 0.5, "after": 0, "page": (15.6, 23.4),
              "margins": (2.0, 2.4, 1.9, 1.9)}},
    {"id": "draft", "title": "Wide-margin draft", "blurb": "A4, 12 point, one-and-a-half spacing, line numbers and a wide right margin "
     "for notes by hand.",
     "tex": r"""\geometry{a4paper,top=2.5cm,bottom=2.5cm,left=2.5cm,right=6cm}
\usepackage{setspace}\setstretch{1.5}
\AtBeginDocument{\fontsize{12}{14.5}\selectfont\renewcommand\normalsize{\fontsize{12}{14.5}\selectfont}\raggedright\setlength{\parindent}{1.2em}}
% bidi (for Arabic and Hebrew, loaded by style/preamble.tex) wants lineno before it; this does what it would have done then
\usepackage{lineno}
\makeatletter\@ifpackageloaded{bidi}{\InputIfFileExists{lineno-xetex-bidi.def}{}{}\csname @bidi@linenoloaded@true\endcsname}{}\makeatother
\AtBeginDocument{\linenumbers}
""",
     "docx": {"font": "Times New Roman", "size": 12, "line": 360, "indent": 0.63, "after": 0, "page": (21.0, 29.7),
              "margins": (2.5, 2.5, 2.5, 6.0)}},
    {"id": "cup", "title": "Cambridge-style monograph", "press": "Cambridge University Press",
     "blurb": "About a Cambridge academic book page: 152 × 229 mm, Times-like type at 10.5 point.",
     "tex": r"""\geometry{paperwidth=152mm,paperheight=229mm,top=18mm,bottom=22mm,inner=18mm,outer=18mm}
\IfFontExistsTF{TeX Gyre Termes}{\setmainfont{TeX Gyre Termes}[Ligatures=TeX]}{}
\AtBeginDocument{\fontsize{10.5}{13}\selectfont\renewcommand\normalsize{\fontsize{10.5}{13}\selectfont}\setlength{\parindent}{1em}}
\usepackage{setspace}\setstretch{1}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\large\bfseries}{\thesection}{0.8em}{}
\titleformat{\subsection}{\normalfont\normalsize\bfseries}{\thesubsection}{0.8em}{}
""",
     "docx": {"font": "Times New Roman", "size": 10.5, "line": 250, "indent": 0.4, "after": 0, "page": (15.2, 22.9),
              "margins": (1.8, 2.2, 1.8, 1.8)}},
    {"id": "oup", "title": "Oxford-style monograph", "press": "Oxford University Press",
     "blurb": "About an Oxford academic book page: 156 × 234 mm, an old-style serif at 10.5 point, small-capital headings.",
     "tex": r"""\geometry{paperwidth=156mm,paperheight=234mm,top=20mm,bottom=24mm,inner=20mm,outer=20mm}
\IfFontExistsTF{Libertinus Serif}{\setmainfont{Libertinus Serif}[Ligatures=TeX,Numbers=OldStyle]}{}
\AtBeginDocument{\fontsize{10.5}{13.4}\selectfont\renewcommand\normalsize{\fontsize{10.5}{13.4}\selectfont}\setlength{\parindent}{1em}}
\usepackage{setspace}\setstretch{1}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\normalsize\scshape}{\thesection}{0.8em}{}
\titleformat{\subsection}{\normalfont\normalsize\itshape}{\thesubsection}{0.8em}{}
""",
     "docx": {"font": "Palatino Linotype", "size": 10.5, "line": 256, "indent": 0.4, "after": 0, "page": (15.6, 23.4),
              "margins": (2.0, 2.4, 2.0, 2.0), "caps": True}},
    {"id": "brill", "title": "Brill-style volume", "press": "Brill",
     "blurb": "About a Brill page: 155 × 235 mm, the Brill typeface when it is installed (else Garamond), 10 point.",
     "tex": r"""\geometry{paperwidth=155mm,paperheight=235mm,top=21mm,bottom=25mm,inner=21mm,outer=21mm}
\IfFontExistsTF{Brill}{\setmainfont{Brill}[Ligatures=TeX]}{\IfFontExistsTF{EB Garamond}{\setmainfont{EB Garamond}[Ligatures=TeX]}{}}
\AtBeginDocument{\fontsize{10}{13}\selectfont\renewcommand\normalsize{\fontsize{10}{13}\selectfont}\setlength{\parindent}{1em}}
\usepackage{setspace}\setstretch{1}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\normalsize\bfseries}{\thesection}{0.8em}{}
\titleformat{\subsection}{\normalfont\normalsize\itshape}{\thesubsection}{0.8em}{}
""",
     "docx": {"font": "Brill", "size": 10, "line": 260, "indent": 0.4, "after": 0, "page": (15.5, 23.5),
              "margins": (2.1, 2.5, 2.1, 2.1)}},
    {"id": "routledge", "title": "Routledge-style book", "press": "Routledge (Taylor & Francis)",
     "blurb": "About a Routledge humanities book page: 156 × 234 mm, Times-like type at 10 point.",
     "tex": r"""\geometry{paperwidth=156mm,paperheight=234mm,top=19mm,bottom=23mm,inner=20mm,outer=20mm}
\IfFontExistsTF{TeX Gyre Termes}{\setmainfont{TeX Gyre Termes}[Ligatures=TeX]}{}
\AtBeginDocument{\fontsize{10}{12.6}\selectfont\renewcommand\normalsize{\fontsize{10}{12.6}\selectfont}\setlength{\parindent}{1em}}
\usepackage{setspace}\setstretch{1}
\usepackage{titlesec}
\titleformat{\section}{\normalfont\large\bfseries}{\thesection}{0.8em}{}
\titleformat{\subsection}{\normalfont\normalsize\bfseries\itshape}{\thesubsection}{0.8em}{}
""",
     "docx": {"font": "Times New Roman", "size": 10, "line": 252, "indent": 0.4, "after": 0, "page": (15.6, 23.4),
              "margins": (1.9, 2.3, 2.0, 2.0)}},
]
BY_ID = {x["id"]: x for x in LOOKS}


# ------------------------------------------------------------------ the Word file
def _tw(cm: float) -> int:
    return round(cm * 567)


def make_docx(spec: dict, base: Path | None = None) -> bytes:
    """A Word reference file: the app's default one with the look's font, sizes, spacing and page set-up."""
    base = base or ENGINE / "reference.docx"
    zin = zipfile.ZipFile(base)
    out = io.BytesIO()
    zout = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED)
    font, size = spec["font"], spec["size"]
    hp = str(round(size * 2))
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename in ("word/styles.xml", "word/footer1.xml"):
            s = data.decode("utf-8").replace("Times New Roman", font)
            if item.filename == "word/styles.xml":
                s = _style(s, "Normal", lambda b: _sz(_ind(_spacing(b, line=spec["line"], after=round(spec["after"] * 20)),
                                                                 _tw(spec["indent"])), hp))
                s = _style(s, "BodyText", lambda b: _spacing(b, after=round(spec["after"] * 20)))
                s = _style(s, "FirstParagraph", lambda b: _spacing(b, after=round(spec["after"] * 20)))
                s = _style(s, "FootnoteText", lambda b: _sz(b, str(max(16, round(size * 2) - 4))))
                if spec.get("caps"):
                    for h in ("Heading1", "Heading2"):
                        s = _style(s, h, lambda b: b.replace("<w:rPr>", "<w:rPr><w:smallCaps/>", 1) if "<w:smallCaps/>" not in b else b)
            data = s.encode("utf-8")
        elif item.filename == "word/document.xml":
            s = data.decode("utf-8")
            w, h = spec["page"]
            t, b, l, r = spec["margins"]
            pg = f'<w:pgSz w:w="{_tw(w)}" w:h="{_tw(h)}"/><w:pgMar w:top="{_tw(t)}" w:bottom="{_tw(b)}" w:left="{_tw(l)}" w:right="{_tw(r)}" w:header="567" w:footer="567" w:gutter="0"/>'
            s = re.sub(r"<w:pgSz[^>]*/>", "", s)
            s = re.sub(r"<w:pgMar[^>]*/>", pg, s, count=1) if "<w:pgMar" in s else s.replace("</w:sectPr>", pg + "</w:sectPr>", 1)
            data = s.encode("utf-8")
        zout.writestr(item, data)
    zout.close()
    return out.getvalue()


def _style(xml: str, sid: str, fn) -> str:
    m = re.search(rf'<w:style [^>]*w:styleId="{sid}"[^>]*>.*?</w:style>', xml, re.S)
    return xml if not m else xml[:m.start()] + fn(m.group(0)) + xml[m.end():]


def _ensure(block: str, tag: str) -> str:
    if f"<w:{tag}>" in block or f"<w:{tag}/>" in block:
        return block.replace(f"<w:{tag}/>", f"<w:{tag}></w:{tag}>")
    return re.sub(r"(<w:name [^>]*/>)", rf"\1<w:{tag}></w:{tag}>", block, count=1) if tag == "pPr" else block.replace("</w:style>", f"<w:{tag}></w:{tag}></w:style>")


def _spacing(b: str, line: int | None = None, after: int | None = None) -> str:
    b = _ensure(b, "pPr")
    m = re.search(r"<w:spacing[^>]*/>", b)
    attrs = dict(re.findall(r'w:(\w+)="([^"]*)"', m.group(0))) if m else {}
    if line is not None:
        attrs.update(line=str(line), lineRule="auto")
    if after is not None:
        attrs["after"] = str(after)
    tag = "<w:spacing " + " ".join(f'w:{k}="{v}"' for k, v in attrs.items()) + "/>"
    return b.replace(m.group(0), tag, 1) if m else b.replace("<w:pPr>", "<w:pPr>" + tag, 1)


def _ind(b: str, first: int) -> str:
    b = _ensure(b, "pPr")
    tag = f'<w:ind w:firstLine="{first}"/>'
    return re.sub(r"<w:ind[^>]*/>", tag, b, count=1) if "<w:ind" in b else b.replace("</w:pPr>", tag + "</w:pPr>", 1)


def _sz(b: str, hp: str) -> str:
    b = _ensure(b, "rPr")
    b = re.sub(r'<w:sz w:val="\d+"/>', f'<w:sz w:val="{hp}"/>', b) if "<w:sz " in b else b.replace("</w:rPr>", f'<w:sz w:val="{hp}"/></w:rPr>', 1)
    return re.sub(r'<w:szCs w:val="\d+"/>', f'<w:szCs w:val="{hp}"/>', b)


# ------------------------------------------------------------------ in the project
def rel_files(lid: str) -> tuple[str, str]:
    return f"style/templates/look-{lid}.tex", f"style/templates/look-{lid}.docx"


def tex_text(look: dict) -> str:
    return (f"% {look['title']} --- a look from the {WD.APP} app (looks.py), added after style/preamble.tex.\n"
            "% Change it freely: it belongs to this project now.\n" + look["tex"])


def current(root: Path, cid: str = "") -> str:
    """The id of the look in force (for the chapter when one is given), "house" when none, "own" for one's own files."""
    import templates as TP
    st = TP.state(root, cid)
    used = st["pdf-template"]["used"]
    m = re.fullmatch(r"style/templates/look-([\w-]+)\.tex", used or "")
    if m and m.group(1) in BY_ID:
        return m.group(1)
    return "own" if used or st["docx-reference"]["used"] else "house"


def use(root: Path, lid: str, cid: str = "") -> list[str]:
    """Writes the look's two files into the project (when not there already) and sets them; "house" clears both."""
    import templates as TP
    if lid not in BY_ID:
        raise ValueError("no such look")
    look = BY_ID[lid]
    if not look["tex"]:
        TP.set_value(root, "pdf-template", "", cid)
        TP.set_value(root, "docx-reference", "", cid)
        return []
    tex, docx = rel_files(lid)
    made = []
    (root / "style" / "templates").mkdir(parents=True, exist_ok=True)
    if not (root / tex).exists():
        (root / tex).write_text(tex_text(look), encoding="utf-8")
        made.append(tex)
    if not (root / docx).exists():
        (root / docx).write_bytes(make_docx(look["docx"]))
        made.append(docx)
    TP.set_value(root, "pdf-template", tex, cid)
    TP.set_value(root, "docx-reference", docx, cid)
    return made


# ------------------------------------------------------------------ previews
def excerpt(text: str, words: int = 900) -> str:
    """The front matter and the opening paragraphs (about `words` words), with the notes they use."""
    m = re.match(r"\A---\n.*?\n(?:---|\.\.\.)\n", text, re.S)
    fm, body = (m.group(0), text[m.end():]) if m else ("", text)
    blocks = re.split(r"\n{2,}", body)
    notes, keep, n = {}, [], 0
    cur = None
    for b in blocks:
        k = re.match(r"\[\^([^\]]+)\]:", b)
        if k:
            cur = k.group(1)
            notes[cur] = b
        elif cur and b.startswith(("    ", "\t")):
            notes[cur] += "\n\n" + b
        else:
            cur = None
            if n < words and not re.match(r"#+\s*(Bibliography|References|Works Cited)\b", b.strip(), re.I):
                keep.append(b)
                n += len(b.split())
    used = set(re.findall(r"\[\^([^\]\s]+)\](?!:)", "\n\n".join(keep)))
    return fm + "\n" + "\n\n".join(keep) + "\n\n" + "\n\n".join(v for k, v in notes.items() if k in used) + "\n"


def preview_key(root: Path, cid: str, lid: str) -> str:
    look = BY_ID[lid]
    src = excerpt(P.chapter_file(root, cid).read_text(encoding="utf-8"))
    house = (root / "style" / "preamble.tex")
    h = hashlib.md5((VERSION + lid + (look["tex"] or "") + src + (house.read_text(encoding="utf-8", errors="replace") if house.exists() else "")).encode("utf-8"))
    return h.hexdigest()[:12]


def _dir(root: Path, cid: str) -> Path:
    return root / "build" / "looks" / cid


def preview_png(root: Path, cid: str, lid: str) -> Path | None:
    d = _dir(root, cid)
    p = d / f"{lid}-{preview_key(root, cid, lid)}.png"
    return p if p.exists() else None


def preview_cmd(root: Path, cid: str, lid: str) -> tuple[list[str], str]:
    """(command, output) that sets the chapter's opening with the look and makes a picture of its first page."""
    import templates as TP
    look = BY_ID[lid]
    d = _dir(root, cid)
    d.mkdir(parents=True, exist_ok=True)
    key = preview_key(root, cid, lid)
    rd = d.relative_to(root).as_posix()
    (d / "excerpt.md").write_text(excerpt(P.chapter_file(root, cid).read_text(encoding="utf-8")), encoding="utf-8")
    src = TP.page_setup().highlight_filter((root / "style" / "defaults" / "pdf.yaml").read_text(encoding="utf-8"))   # as every build
    if look["tex"]:
        (d / f"{lid}.tex").write_text(tex_text(look), encoding="utf-8")
        src = TP._rewrite(src, "pdf-template", f"{rd}/{lid}.tex", False)
    (d / f"{lid}.yaml").write_text(src, encoding="utf-8")
    pdf, png = f"{rd}/{lid}.pdf", f"{rd}/{lid}-{key}.png"
    for old in d.glob(f"{lid}-*.png"):
        old.unlink()
    pan = f"pandoc {rd}/excerpt.md --resource-path .:{P.chapters_rel(root)} --defaults {rd}/{lid}.yaml -o {pdf}"
    pic = shlex.join([sys.executable, str(Path(__file__).resolve().parent / "pdfpic.py"), pdf, png])   # not qlmanage: see there
    return ["sh", "-c", f"{pan} && {pic}"], pdf


# ------------------------------------------------------------------ routes
def _cid(S, root: Path, cid: str) -> str:
    if cid and S.ID_RE.match(cid) and P.chapter_file(root, cid).exists():
        return cid
    if P.is_paper(root):
        return P.PAPER_ID
    fs = [f.stem for f in P.chapter_files(root) if not f.stem.endswith(("_reviewed", "_merged")) and not f.stem.startswith("_")]
    return fs[0] if fs else ""


def route_preview(S, v: dict, form: dict) -> dict:
    import exports as X
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = _cid(S, root, g("chapter"))
    lid = g("id")
    if not cid or lid not in BY_ID:
        return {"ok": False, "error": "nothing to preview"}
    if not (root / "style" / "defaults" / "pdf.yaml").exists():
        return {"ok": False, "error": "this project has no style/defaults/pdf.yaml (use Add tools on the projects list)"}
    cmd, out = preview_cmd(root, cid, lid)
    jid = X.start_job(f"Preview of the look “{BY_ID[lid]['title']}”", cmd, root, S.tool_env(root), output=out, back=(f"/layout/{cid}", "Layout"), keep=False)
    return {"ok": True, "job": jid}


def route_use(S, v: dict, form: dict) -> dict:
    root = Path(v["path"])
    g = lambda k: (form.get(k) or [""])[0]  # noqa: E731
    cid = g("chapter")
    if cid and (not S.ID_RE.match(cid) or not P.chapter_file(root, cid).exists()):
        return {"ok": False, "error": "no such chapter"}
    try:
        made = use(root, g("id"), cid)
    except (ValueError, OSError) as ex:
        return {"ok": False, "error": str(ex)}
    return {"ok": True, "made": made, "current": current(root, g("view") or cid)}


def image(S, v: dict, q: dict) -> bytes | None:
    root = Path(v["path"])
    cid = _cid(S, root, (q.get("chapter") or [""])[0])
    lid = (q.get("id") or [""])[0]
    if not cid or lid not in BY_ID:
        return None
    p = preview_png(root, cid, lid)
    return p.read_bytes() if p else None


def page(S, v: dict, q: dict) -> bytes:
    import templates as TP
    root = Path(v["path"])
    e = S.e
    want = (q.get("chapter") or [""])[0]
    cid = _cid(S, root, want)
    paper = P.is_paper(root)
    on_chapter = bool(want) and not paper
    cur_all, cur_ch = current(root), current(root, cid) if on_chapter else ""
    try:
        import volmeta as VM
        ctitle = (VM.read_chapter(root, cid).get("fields") or {}).get("title") or cid
    except Exception:                                      # noqa: BLE001
        ctitle = cid
    cards = []
    for lk in LOOKS:
        lid = lk["id"]
        has = preview_png(root, cid, lid) is not None if cid else False
        tags = []
        if lid == (cur_ch or cur_all):
            tags.append("<span class='tag on'>in use" + (" here" if on_chapter and cur_ch != cur_all else "") + "</span>")
        elif on_chapter and lid == cur_all:
            tags.append("<span class=tag>the volume’s</span>")
        if lk.get("press"):
            tags.append("<span class=tag>approximation</span>")
        btns = ("<button type=button class=p data-use=chapter>Use for this chapter</button><button type=button class=s data-use=all>Use for the whole volume</button>"
                if on_chapter else "<button type=button class=p data-use=all>Use this look</button>")
        cards.append(f"<div class=lk data-id='{lid}' data-has='{1 if has else 0}'><div class=pic><span class=by>No preview yet</span></div>"
                     f"<div class=txt><b>{e(lk['title'])}</b> {' '.join(tags)}<p class=by>{e(lk['blurb'])}</p>"
                     f"<div class=acts>{btns}<button type=button class=s data-pv>Preview</button></div><p class='by err' style='margin:4px 0 0'></p></div></div>")
    st = TP.state(root, cid if on_chapter else "")
    own = [x for x in (st["pdf-template"]["used"], st["docx-reference"]["used"]) if x and not re.search(r"/look-[\w-]+\.(tex|docx)$", x)]
    who = "paper" if paper else "volume"
    body = (f"<style>{CSS}</style><div class=top><h1>Choose a look</h1><button type=button class=p id=all>Preview them all</button></div>"
            f"<p class=by style='max-width:780px'>Each preview is the opening of <b>{e(ctitle)}</b> set with that look. A look changes both the PDF "
            f"and the Word file; it is saved in the {who}’s <span class=mono>style/templates/</span>, so everyone who syncs gets it, and you can always go back to "
            "the default look. Looks marked “approximation” are about the size and density of a typical page from that press, not its official template.</p>"
            f"<div class=grid>{''.join(cards)}</div>"
            "<h2>Your own templates</h2><p class=by style='max-width:780px'>A press’s or journal’s own files: a LaTeX template or preamble for the PDF, a Word "
            "template (.docx or .dotx) for Word. Choose them on the Layout page under Templates; they are copied into the project."
            + (f" In use now: <span class=mono>{e(', '.join(own))}</span>." if own else "") + "</p>"
            f"<p><a href='/layout/{e(cid)}'>Templates on the Layout page…</a></p>"
            f"<script>const LK={json.dumps({'chapter': cid, 'on': on_chapter, 'v': '' if S.ROOT_OVERRIDE else v['name'], 'token': S.TOKEN})};{JS}</script>")
    return S.page("Choose a look", body)


CSS = """
main{max-width:1180px}.top{display:flex;align-items:center;gap:16px}.top h1{flex:1}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:18px;margin:18px 0 28px}
.lk{border:1px solid #E3DED3;border-radius:10px;background:#fff;overflow:hidden;display:flex;flex-direction:column}
.lk .pic{aspect-ratio:210/297;background:#F3F0E9;display:flex;align-items:center;justify-content:center;border-bottom:1px solid #E3DED3;overflow:hidden}
.lk .pic img{width:100%;height:100%;object-fit:contain;background:#fff;cursor:zoom-in}
#lbox{position:fixed;inset:0;z-index:90;background:rgba(30,32,36,.72);display:flex;align-items:center;justify-content:center;cursor:zoom-out;padding:20px}#lbox img{max-height:100%;max-width:100%;box-shadow:0 10px 40px rgba(0,0,0,.4);background:#fff}
.lk .txt{padding:10px 12px 12px;display:flex;flex-direction:column;gap:4px;flex:1}.lk .txt p{margin:2px 0 6px;font-size:13px}
.lk .acts{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:auto}.lk .acts button{font-size:12.5px;padding:3px 10px}
.lk .acts a{font-size:12.5px}.tag{display:inline-block;font:600 11px system-ui;padding:1px 7px;border-radius:9px;background:#EEE9DC;color:#5B636B}
.tag.on{background:#DDEFE3;color:#1B5E2E}.lk.on{border-color:#1F5C73;box-shadow:0 0 0 2px #CFE3EA}
.spin{width:22px;height:22px;border:3px solid #D6D0C3;border-top-color:#1F5C73;border-radius:50%;animation:sp 1s linear infinite}@keyframes sp{to{transform:rotate(360deg)}}
"""

JS = r"""
const $$=s=>[...document.querySelectorAll(s)];const A=u=>u+(LK.v?(u.includes('?')?'&':'?')+'v='+encodeURIComponent(LK.v):'');
async function post(u,d){const b=new URLSearchParams(Object.assign({token:LK.token},d));return (await fetch(A(u),{method:'POST',body:b})).json()}
function img(card){const p=card.querySelector('.pic');p.innerHTML='';const i=new Image();i.alt='A page set with this look';i.src=A('/looks/img?id='+card.dataset.id+'&chapter='+encodeURIComponent(LK.chapter)+'&t='+Date.now());
 i.onerror=()=>{p.innerHTML='<span class=by>No picture of the page could be made here</span>'};p.append(i)}
const queue=[];let running=0;
async function pv(card){const p=card.querySelector('.pic');p.innerHTML='<div class=spin title="Setting the page…"></div>';
 const j=await post('/looks/preview',{id:card.dataset.id,chapter:LK.chapter});if(!j.ok){p.innerHTML='<span class=by></span>';p.firstChild.textContent=j.error||'Could not start';return}
 while(true){await new Promise(r=>setTimeout(r,900));const s=await (await fetch(A('/api/job/'+j.job))).json();if(s.status==='running')continue;
  if(s.status==='done'){img(card);card.dataset.has='1'}
  else{p.innerHTML='<span class=by>Could not set it. <a target=_blank>What happened</a></span>';p.querySelector('a').href=A('/job/'+j.job)}break}}
async function drain(){if(running>=2||!queue.length)return;running++;const c=queue.shift();try{await pv(c)}finally{running--;drain()}}
function want(c){if(!queue.includes(c))queue.push(c);drain()}
$$('.lk').forEach(c=>{if(c.dataset.has==='1')img(c);if(c.querySelector('.tag.on'))c.classList.add('on');
 c.querySelector('[data-pv]').onclick=()=>want(c);
 c.querySelectorAll('[data-use]').forEach(b=>b.onclick=async()=>{const j=await post('/looks/use',{id:c.dataset.id,chapter:b.dataset.use==='chapter'?LK.chapter:'',view:LK.on?LK.chapter:''});
  if(!j.ok){c.querySelector('.err').textContent=j.error||'Not changed';return}location.reload()})});
document.addEventListener('click',e=>{const i=e.target.closest('.pic img');if(!i)return;const o=document.createElement('div');o.id='lbox';const big=new Image();big.src=i.src;big.alt=i.alt;o.append(big);o.onclick=()=>o.remove();document.body.append(o)});
document.addEventListener('keydown',e=>{if(e.key==='Escape'){const o=document.getElementById('lbox');if(o)o.remove()}});
document.getElementById('all').onclick=()=>$$('.lk').forEach(c=>{if(c.dataset.has!=='1')want(c)});
"""
