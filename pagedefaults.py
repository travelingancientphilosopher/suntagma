"""pagedefaults.py --- what an option of Layout's Page and Type gives when it is left on Default.

usual(root, chapter) -> {"pdf": {...}, "word": {...}}, each {option: words for the list's first line, "mm": [top, bottom, inner,
outer]}. Read from the files the build uses, so a project's own style/ and a chosen look or template count:
  PDF, Typst          page_setup.typst_yaml and style-default/typst/house.typst (fixed values)
  PDF, LaTeX          style/defaults/pdf.yaml, style/preamble.tex, then the look or template
  PDF, a translation  style/facing-preamble.tex
  Word                the reference .docx: its page, and its Normal and Footnote Text styles
What cannot be told (a whole LaTeX template of one's own, say) is left out, and the page shows plain "Default".
"""
from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

import paths as P
import templates as TP

STYLE = Path(__file__).resolve().parent / "engine" / "style-default"
NAMES = [("A4", 210, 297), ("US Letter", 215.9, 279.4), ("A5", 148, 210), ("B5", 176, 250), ("US Legal", 215.9, 355.6),
         ("Royal octavo", 156, 234), ("Demy octavo", 138, 216), ("Crown octavo", 123, 186)]
RUNNING = {"running-head": "Author: Title", "running-head-place": "centered"}


def usual(root: Path, cid: str = "", path: str | None = None) -> dict:
    """`path`: the PATH the builds run with (is Typst there?)."""
    root = Path(root)
    PS = TP.page_setup()
    PS.typst_available = lambda: bool(shutil.which("typst", path=path))
    book = cid == "@book"
    st = TP.state(root, "" if book else cid)
    used = {} if book else {k: x["used"] for k, x in st.items() if x["used"] and x["exists"]}
    pdf = _facing(root, PS) if book else _pdf(root, PS, used.get("pdf-template", ""))
    return {"pdf": pdf, "word": _word(root, book, used.get("docx-reference", ""))}


# ------------------------------------------------------------------ words
def _num(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _paper(w: float | None, h: float | None) -> str:
    if not w or not h:
        return ""
    return next((n for n, a, b in NAMES if abs(a - w) < .8 and abs(b - h) < .8), f"{_num(round(w, 1))} × {_num(round(h, 1))} mm")


def _spacing(x: float) -> str:
    x = round(x, 1) if abs(x - round(x, 1)) < .02 else round(x, 2)
    return {1: "single", 2: "double"}.get(x) or _num(x)


def _margins(m: list) -> dict:
    """[top, bottom, inner, outer] in mm, and as one writes them in one field."""
    if None in m:
        return {"mm": ["" if x is None else _num(round(x, 1)) for x in m]}
    c = [_num(round(x / 10, 2)) + "cm" for x in m]
    short = c[:1] if len(set(c)) == 1 else [c[0], c[2]] if c[0] == c[1] and c[2] == c[3] else c
    return {"mm": [_num(round(x, 1)) for x in m], "margins": " ".join(short)}


def _read(root: Path, rel: str) -> str:
    """A file of the project, else the one the app gives new projects."""
    for f in (root / rel, STYLE / rel.removeprefix("style/")):
        if f.is_file():
            return f.read_text(encoding="utf-8", errors="replace")
    return ""


# ------------------------------------------------------------------ LaTeX
def _tex(src: str) -> str:
    return re.sub(r"(?m)(?<!\\)%.*$", "", src)


def _mm(x: str) -> float | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?|\.\d+)\s*(mm|cm|in|pt|bp)\s*", x)
    return float(m.group(1)) * {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72.27, "bp": 25.4 / 72}[m.group(2)] if m else None


def _geometry(src: str, w=None, h=None) -> tuple:
    """(width, height, [top, bottom, inner, outer]) in mm after every geometry line of a preamble, in order."""
    m = dict.fromkeys(("top", "bottom", "inner", "outer"))
    sides = {"margin": ("top", "bottom", "inner", "outer"), "vmargin": ("top", "bottom"), "hmargin": ("inner", "outer"),
             "tmargin": ("top",), "bmargin": ("bottom",), "left": ("inner",), "lmargin": ("inner",), "right": ("outer",), "rmargin": ("outer",),
             "top": ("top",), "bottom": ("bottom",), "inner": ("inner",), "outer": ("outer",)}
    for g in re.finditer(r"\\usepackage\s*\[([^\]]*)\]\s*\{geometry\}|\\geometry\s*\{((?:[^{}]|\{[^{}]*\})*)\}", src):
        for opt in re.split(r",(?![^{]*\})", g.group(1) or g.group(2) or ""):
            k, _, x = opt.strip().partition("=")
            k, x = k.strip(), x.strip()
            name = next((n for n, a, b in NAMES if (x if k == "paper" else k) == n.lower().replace("us ", "") + "paper"), "")
            if name:
                w, h = next((a, b) for n, a, b in NAMES if n == name)
            elif k == "paperwidth":
                w = _mm(x)
            elif k == "paperheight":
                h = _mm(x)
            elif k == "papersize":
                two = x.strip("{}").split(",")
                w, h = _mm(two[0]), _mm(two[-1])
            elif k in sides:
                two = x.strip("{}").split(",")
                for i, s in enumerate(sides[k]):
                    m[s] = _mm(two[min(i, len(two) - 1)] if len(sides[k]) == 2 else x)
    return w, h, list(m.values())


def _font(src: str) -> str:
    """The text font of a preamble that tries several: the first that is installed; "" when that cannot be told."""
    import fonts
    names = re.findall(r"\\setmainfont\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}", src)
    have = {n.casefold() for n in fonts.families()["all"]}
    return next((n for n in names if n.casefold() in have), "")


def _facing(root: Path, PS) -> dict:
    src = _tex(_read(root, "style/facing-preamble.tex"))
    w, h, m = _geometry(src)
    out = {"paper": _paper(w, h), "font": _font(src), **_margins(m)}
    c = re.search(r"\\documentclass\s*\[[^\]]*?\b(\d+)pt", src)
    size = int(c.group(1)) if c else 10
    if not re.search(r"\\setstretch|\\linespread|\\(?:one|double)(?:half)?spacing", src):
        out["line-spacing"] = "single"
    if "\\normalsize" not in src:
        out["size"] = f"{size} pt"
    own = PS.points(PS.for_output(PS.read(root), "pdf").get("size"))        # LaTeX's note size goes with the text size (facing_pdf.py)
    near = min((10, 11, 12), key=lambda x: abs(x - own)) if own else size
    if near in (10, 11, 12) and not re.search(r"renewcommand\W*\\footnotesize", src):
        out["footnote-size"] = f"{near - 2} pt"
    return out


def _pdf(root: Path, PS, template: str) -> dict:
    yaml = _read(root, "style/defaults/pdf.yaml")
    num = re.search(r"(?m)^number-sections:\s*(\w+)", yaml)
    out = {"numbered-headings": "numbered" if num and PS.numbered(num.group(1)) else "not numbered"}
    if not template and PS.pdf_engine(root, PS.read(root), yaml) == "typst":
        t = PS.TYPST_MARGINS
        return {**out, **RUNNING, "paper": "A4", "font": "Libertinus Serif", "size": "11 pt", "footnote-size": "9.5 pt",
                "line-spacing": _spacing(1 + .07 * 1.5), **_margins([t["top"], t["bottom"], t["left"], t["right"]])}
    if template and TP.is_full_template(root, template):
        return {}
    var = lambda k: (re.search(r"(?m)^\s+" + k + r":\s*[\"']?([\w.]+)", yaml) or ["", ""])[1]  # noqa: E731
    pre, more = _tex(_read(root, "style/preamble.tex")), _tex(_read(root, template)) if template else ""
    page = PS.PAPERS.get(var("papersize").lower(), (None, None))
    w, h, m = _geometry(pre + "\n" + more, *page)
    out.update({"paper": _paper(w, h), "font": _font(more) or _font(pre), **_margins(m)})
    if "fancyhead" not in more and "pagestyle" not in more and "\\fancyhead[C]" in pre:
        out.update(RUNNING)
    big = re.findall(r"\\renewcommand\\normalsize\{\\fontsize\{([\d.]+)\}", more)
    size = PS.points(big[-1] if big else var("fontsize"))
    if size:
        out["size"] = f"{_num(size)} pt"
    note = re.findall(r"\\footnotelayout\{[^\n]*?\\fontsize\{([\d.]+)\}", pre + "\n" + more)
    if note:
        out["footnote-size"] = f"{_num(float(note[-1]))} pt"
    line = re.findall(r"\\setstretch\{([\d.]+)\}", pre)
    if line and not more:                                    # a look sets its own distance from line to line: no short word for it
        s = float(line[-1])
        out["line-spacing"] = _spacing(1 + (s - 1) * 1.5 if s > 1 else s)       # the other way round in page_setup.pdf_tex
    return {k: x for k, x in out.items() if x}


# ------------------------------------------------------------------ Word
def _word(root: Path, book: bool, template: str) -> dict:
    yaml = _read(root, "style/defaults/docx.yaml")
    ref = "style/reference.docx" if book else template or (re.search(r"(?m)^reference-doc:\s*[\"']?([^\s\"']+)", yaml) or ["", "style/reference.docx"])[1]
    f = next((x for x in (root / ref, STYLE / "reference.docx") if x.is_file()), None)
    if not f:
        return {}
    with zipfile.ZipFile(f) as z:
        doc, sty = (z.read("word/" + n).decode("utf-8", "replace") for n in ("document.xml", "styles.xml"))
    num = re.search(r"(?m)^number-sections:\s*(\w+)", yaml)
    out = {"numbered-headings": "numbered" if num and num.group(1).lower() in ("true", "yes", "on") else "not numbered", **RUNNING}
    sect = (re.findall(r"<w:sectPr\b.*?</w:sectPr>", doc, re.S) or [""])[-1]
    tag = lambda x, t: dict(re.findall(r'w:(\w+)="([^"]*)"', (re.search(rf"<w:{t}\b[^>]*>", x) or [""])[0]))  # noqa: E731
    mm = lambda a, k: abs(int(a[k])) / 1440 * 25.4 if re.fullmatch(r"-?\d+", a.get(k, "")) else None  # noqa: E731
    size, mar = tag(sect, "pgSz"), tag(sect, "pgMar")
    out["paper"] = _paper(mm(size, "w"), mm(size, "h"))
    out.update(_margins([mm(mar, k) for k in ("top", "bottom", "left", "right")]))
    style = lambda sid: (re.search(rf'<w:style [^>]*w:styleId="{sid}"[^>]*>.*?</w:style>', sty, re.S) or [""])[0]  # noqa: E731
    base, normal, note = (re.search(r"<w:docDefaults>.*?</w:docDefaults>", sty, re.S) or [""])[0], style("Normal"), style("FootnoteText")
    out["font"] = next((a["ascii"] for a in (tag(normal, "rFonts"), tag(base, "rFonts")) if a.get("ascii")), "")
    points = lambda *xs: next((f"{_num(int(a['val']) / 2)} pt" for a in (tag(x, "sz") for x in xs) if a.get("val", "").isdigit()), "")  # noqa: E731
    out["size"], out["footnote-size"] = points(normal, base), points(note, normal, base)
    ln = next((a for a in (tag(normal, "spacing"), tag(base, "spacing")) if a.get("line")), {"line": "240"})
    if ln.get("lineRule", "auto") == "auto" and ln["line"].isdigit():
        out["line-spacing"] = _spacing(int(ln["line"]) / 240)
    return {k: x for k, x in out.items() if x}
