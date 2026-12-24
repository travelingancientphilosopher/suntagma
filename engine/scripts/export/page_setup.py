#!/usr/bin/env python3
"""
page_setup.py --- paper, font, type sizes and line spacing for the PDF and the Word file, from project.yaml.

    page:                      # for the PDF and the Word file both
      paper: a4                #   a4, letter, a5, b5, royal (156x234mm), demy (138x216mm), crown, or e.g. 6x9in
      font: Times New Roman    #   any installed font
      size: 12pt               #   the text
      footnote-size: 10pt
      line-spacing: 1.5        #   single, 1.5, double, or a number
      margins: 2.5cm           #   all four; or two values: top/bottom left/right; or four: top bottom inner outer, where
                               #   `auto` leaves one as it is (auto 30mm auto auto: only the bottom margin is changed)
      original-font: GFS Didot #   a facing translation: the original's own font
      original-size: 11.5pt    #   and its own text size (the lines stay as far apart as the translation's)
      running-head: title      #   author-title (the house style), title, author, own (the words below) or none; not on page 1
      running-head-text: 'Draft, May 2027'
      running-head-place: left #   center, left or right
      pdf:                     # only for the PDF (wins over the lines above)
        font: Libertinus Serif
        size: 11pt
      word:                    # only for the Word file
        line-spacing: double

Anything left out stays as the house style has it (style/preamble.tex for the PDF, style/reference.docx for Word).

When `page:` has something in it, the build's pandoc defaults files are copied into an output folder with the settings
in: the PDF ones get a few LaTeX lines (page.tex, read after the house preamble and after a chosen look or template) and
the Word ones a copy of their reference .docx with the font, sizes, spacing and page changed. Nothing in style/ changes.

    python3 page_setup.py --defaults style/defaults --out build/_page/defaults     # prints the folder to use, or nothing

The engine's Makefile runs this for every build; the app imports it for the builds it runs itself. Standard library
only (the app imports it too).
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zipfile
from pathlib import Path

KEYS = ("paper", "font", "original-font", "size", "original-size", "footnote-size", "line-spacing", "margins", "numbered-headings",
        "running-head", "running-head-text", "running-head-place", "engine")
RUNNING = ("author-title", "title", "author", "own", "none")
PLACES = ("center", "left", "right")
PAPERS = {"a4": (210, 297), "a5": (148, 210), "b5": (176, 250), "letter": (215.9, 279.4), "us letter": (215.9, 279.4),
          "legal": (215.9, 355.6), "royal": (156, 234), "royal octavo": (156, 234), "demy": (138, 216),
          "demy octavo": (138, 216), "crown": (123, 186), "crown octavo": (123, 186)}
UNITS = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72}


# ------------------------------------------------------------------------------------------------ reading ---

def _val(v: str) -> str:
    q = re.match(r"\s*'((?:[^']|'')*)'\s*(?:#.*)?$", v)           # single quotes: as it stands, a # too
    if q:
        return q.group(1).replace("''", "'").strip()
    v = re.sub(r"\s+#.*$", "", v).strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v.strip()


def parse_block(text: str) -> dict:
    """The `page:` block of a project.yaml text as {key: value, pdf: {...}, word: {...}} (only known keys)."""
    m = re.search(r"(?m)^page:[ \t]*(?:#.*)?\n((?:(?:[ \t]+.*|)(?:\n|$))*)", text)
    out: dict = {}
    if not m:
        return out
    sub = None
    for line in m.group(1).split("\n"):
        if not line.strip() or line.strip().startswith("#"):
            continue
        ind = len(line) - len(line.lstrip())
        k, _, v = line.strip().partition(":")
        k = k.strip().lower()
        if ind <= 2 or sub is None:
            sub = None
            if k in ("pdf", "word") and not _val(v):
                sub = out.setdefault(k, {})
            elif k in KEYS and _val(v):
                out[k] = _val(v)
        elif k in KEYS and _val(v):
            sub[k] = _val(v)
        if ind <= 2 and k not in ("pdf", "word"):
            sub = None
    return out


def block_text(text: str) -> str:
    """The `page:` block as written (comments included), or ""."""
    m = re.search(r"(?m)^page:[ \t]*(?:#.*)?(?:\n(?:[ \t]*\n)*[ \t]+\S.*)*", text)
    return m.group(0).rstrip("\n") + "\n" if m else ""


def read(root: Path) -> dict:
    try:
        return parse_block((Path(root) / "project.yaml").read_text(encoding="utf-8"))
    except OSError:
        return {}


def for_output(cfg: dict, which: str) -> dict:
    """The settings for "pdf" or "word": the shared ones, then that output's own."""
    s = {k: cfg[k] for k in KEYS if cfg.get(k)}
    own = {k: v for k, v in (cfg.get(which) or {}).items() if v}
    a, b = margins4_mm(own.get("margins")), margins4_mm(s.get("margins"))
    if a and b and None in a:                                                    # its `auto` is the shared margin
        both = [y if x is None else x for x, y in zip(a, b)]
        own["margins"] = " ".join("auto" if x is None else f"{_n(x)}mm" for x in both)
    s.update(own)
    return s


# ------------------------------------------------------------------------------------------------- values ---

def points(v: str) -> float | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(pt)?\s*", str(v or ""), re.I)
    return float(m.group(1)) if m and 4 <= float(m.group(1)) <= 40 else None


def length_mm(v: str) -> float | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(mm|cm|in|pt)\s*", str(v or ""), re.I)
    return float(m.group(1)) * UNITS[m.group(2).lower()] if m else None


def paper_mm(v: str) -> tuple[float, float] | None:
    v = str(v or "").strip().lower()
    if v in PAPERS:
        return PAPERS[v]
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|cm|in)", v)
    return (float(m.group(1)) * UNITS[m.group(3)], float(m.group(2)) * UNITS[m.group(3)]) if m else None


def margins4_mm(v: str) -> tuple | None:
    """(top, bottom, inner, outer) in mm, for a book with left and right pages; None for one that is `auto`."""
    words = str(v or "").lower().split()
    bits = [length_mm(w) for w in words]
    if len(bits) not in (1, 2, 4) or all(b is None for b in bits):
        return None
    if any(b is None and (w != "auto" or len(bits) < 4) for b, w in zip(bits, words)):
        return None
    return tuple(bits) if len(bits) == 4 else (bits[0], bits[0], bits[-1], bits[-1])


def margin_sides(v: str) -> dict:
    """{top, bottom, left, right} in mm where left and right pages are alike: of four values, the top one goes for the
    bottom too and the sides share the mean of inner and outer. With `auto` among them, only the ones given."""
    m = margins4_mm(v)
    if not m:
        return {}
    if None not in m:
        side = (m[2] + m[3]) / 2
        m = (m[0], m[0], side, side)
    return {k: x for k, x in zip(("top", "bottom", "left", "right"), m) if x is not None}


def spacing(v: str) -> float | None:
    v = str(v or "").strip().lower()
    named = {"single": 1.0, "1": 1.0, "1.15": 1.15, "1.5": 1.5, "one and a half": 1.5, "double": 2.0, "2": 2.0}
    if v in named:
        return named[v]
    try:
        f = float(v)
    except ValueError:
        return None
    return f if 0.8 <= f <= 3 else None


def numbered(v) -> bool | None:
    """numbered-headings: yes/true/on -> True, no/false/off -> False, anything else (or not set) -> None."""
    v = str(v or "").strip().lower()
    return True if v in ("yes", "true", "on", "1") else False if v in ("no", "false", "off", "0") else None


def problems(cfg: dict) -> list[str]:
    """What in the block cannot be used, in words."""
    out = []
    for where, s in [("", cfg)] + [(w + " ", cfg.get(w) or {}) for w in ("pdf", "word")]:
        if s.get("paper") and not paper_mm(s["paper"]):
            out.append(f"{where}paper “{s['paper']}”: use a4, letter, a5, b5, royal, demy, crown or a size such as 156x234mm")
        for k in ("size", "original-size", "footnote-size"):
            if s.get(k) and points(s[k]) is None:
                out.append(f"{where}{k} “{s[k]}”: a size in points, e.g. 12pt")
        if s.get("line-spacing") and spacing(s["line-spacing"]) is None:
            out.append(f"{where}line-spacing “{s['line-spacing']}”: single, 1.5, double or a number")
        if s.get("numbered-headings") and numbered(s["numbered-headings"]) is None:
            out.append(f"{where}numbered-headings “{s['numbered-headings']}”: yes or no")
        if s.get("running-head") and s["running-head"] not in RUNNING:
            out.append(f"{where}running-head “{s['running-head']}”: author-title, title, author, own or none")
        if s.get("running-head-place") and s["running-head-place"] not in PLACES:
            out.append(f"{where}running-head-place “{s['running-head-place']}”: center, left or right")
        if s.get("margins") and not margins4_mm(s["margins"]):
            out.append(f"{where}margins “{s['margins']}”: e.g. 2.5cm, or 2.5cm 3cm (top and bottom, left and right), or four: top bottom inner outer (auto for one that stays as it is)")
    return out


def _n(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------------------------------------------- PDF ---

def pdf_tex(s: dict) -> str:
    """LaTeX lines read after the house preamble (and after a look or a template)."""
    out = ["% Made from project.yaml `page:` by page_setup.py. Change project.yaml, not this file.", "\\makeatletter"]
    pm, mm = paper_mm(s.get("paper")), margin_sides(s.get("margins"))
    geo = []
    if pm:
        geo.append(f"paperwidth={_n(pm[0])}mm,paperheight={_n(pm[1])}mm")
    if mm:
        geo.append(",".join(f"{k}={_n(x)}mm" for k, x in mm.items()))
    if geo:
        out.append("\\geometry{" + ",".join(geo) + "}")
        out.append("\\@ifundefined{headwidth}{}{\\AtBeginDocument{\\setlength{\\headwidth}{\\textwidth}}}")   # fancyhdr keeps the old width
    f = (s.get("font") or "").strip()
    if f and re.fullmatch(r"[\w .\-&+']+", f):
        out.append(f"\\IfFontExistsTF{{{f}}}{{\\setmainfont{{{f}}}[Ligatures=TeX]\\setsansfont{{{f}}}[Ligatures=TeX]}}"
                   f"{{\\typeout{{page_setup: the font {f} is not installed; the house font is used}}}}")
    sz = points(s.get("size"))
    if sz:
        out.append(f"\\AtBeginDocument{{\\renewcommand\\normalsize{{\\@setfontsize\\normalsize{{{_n(sz)}}}{{{_n(sz * 1.2)}}}}}\\normalsize}}")
    fz = points(s.get("footnote-size"))
    if fz:
        out.append(f"\\footnotelayout{{\\def\\baselinestretch{{1}}\\fontsize{{{_n(fz)}}}{{{_n(fz * 1.2)}}}\\selectfont}}")
        out.append(f"\\AtBeginDocument{{\\renewcommand\\footnotesize{{\\@setfontsize\\footnotesize{{{_n(fz)}}}{{{_n(fz * 1.2)}}}\\def\\baselinestretch{{1}}\\selectfont}}}}")
    ls = spacing(s.get("line-spacing"))
    if ls:                                         # Word's 1.5 and double are about LaTeX's 1.25 and 1.67 on a 1.2 baseline
        out.append(f"\\AtBeginDocument{{\\setstretch{{{_n(1 + (ls - 1) * 0.5 / 0.75 if ls > 1 else ls)}}}}}")
    nh = numbered(s.get("numbered-headings"))
    if nh is not None:                             # the house preamble sets secnumdepth to 3 itself
        out.append("\\setcounter{secnumdepth}{" + ("3" if nh else "-1000") + "}")
    out += running_tex(s)
    out.append("\\makeatother")
    return "\n".join(out) + "\n"


def running_tex(s: dict) -> list[str]:
    """The running head's place, "none" and own words. (The title or the author alone: filters/running-head.lua, and
    assemble_volume.py for a whole volume.) Nothing when the settings leave it as the house style, or a look, has it."""
    how, own = s.get("running-head"), (s.get("running-head-text") or "").strip()
    if not (how or s.get("running-head-place")):
        return []
    text = "\\chaprunhead"
    if how == "own" and own:
        special = {"\\": "\\textbackslash{}", "~": "\\textasciitilde{}", "^": "\\textasciicircum{}"}
        text = "".join(special.get(c) or ("\\" + c if c in "&%$#_{}" else c) for c in own)
    at = {"left": "L", "right": "R"}.get(s.get("running-head-place") or "", "C")
    head = "" if how == "none" else f"\\fancyhead[{at}]{{\\fontsize{{10}}{{12}}\\selectfont {text}}}"
    return ["\\providecommand{\\chaprunhead}{}", f"\\@ifpackageloaded{{fancyhdr}}{{\\fancyhead{{}}{head}}}{{}}"]


def running_filter(src: str, s: dict, always: bool = False) -> str:
    """The defaults file with filters/running-head.lua in it (before chapter-header.lua, and last) and what it reads."""
    keys = [k for k in ("running-head", "running-head-text", "running-head-place") if s.get(k)]
    m = re.search(r"(?m)^filters:\n((?:  - .*\n)*)", src)
    if not (keys or always) or not m:
        return src
    line = "  - " + str(ENGINE_DIR / "style-default" / "filters" / "running-head.lua") + "\n"
    lines = m.group(1).splitlines(keepends=True)
    at = next((i for i, x in enumerate(lines) if "chapter-header.lua" in x), 0)
    src = src[:m.start(1)] + "".join(lines[:at] + [line] + lines[at:] + [line]) + src[m.end(1):]
    meta = "".join("  ve-" + k + ": '" + s[k].replace("'", "''") + "'\n" for k in keys)
    if re.search(r"(?m)^metadata:\n", src):
        return re.sub(r"(?m)^metadata:\n", lambda _m: "metadata:\n" + meta, src, count=1)
    return src.rstrip("\n") + "\nmetadata:\n" + meta if meta else src


def highlight_filter(src: str) -> str:
    """The LaTeX defaults file with filters/highlight.lua in it, for a project whose own copy is from before that filter:
    LaTeX stops at a highlight or strike-out holding Greek, a citation or an invisible character. After script-switch.lua."""
    m = re.search(r"(?m)^filters:\n((?:  - .*\n)*)", src)
    flt = ENGINE_DIR / "style-default" / "filters" / "highlight.lua"
    if not m or "highlight.lua" in m.group(1) or not flt.is_file():
        return src
    lines = m.group(1).splitlines(keepends=True)
    at = next((i + 1 for i, x in enumerate(lines) if "script-switch.lua" in x), len(lines))
    return src[:m.start(1)] + "".join(lines[:at] + ["  - " + str(flt) + "\n"] + lines[at:]) + src[m.end(1):]


def _font_ok(f) -> str:
    f = str(f or "").strip()
    return f if re.fullmatch(r"[\w .\-&+']+", f) else ""


def facing_tex(s: dict, original: str = "") -> str:
    """LaTeX lines for a facing translation (facing_pdf.py puts them after style/facing-preamble.tex). `original` is the
    original's polyglossia name (greek, latin ...), or "" for a language polyglossia is not set up for."""
    out = ["% Made from project.yaml `page:` by page_setup.py. Change project.yaml, not this file.", "\\makeatletter"]
    pm, mm = paper_mm(s.get("paper")), margins4_mm(s.get("margins"))
    geo = []
    if pm:
        geo.append(f"paperwidth={_n(pm[0])}mm,paperheight={_n(pm[1])}mm")
    if mm:
        geo.append(",".join(f"{k}={_n(x)}mm" for k, x in zip(("top", "bottom", "inner", "outer"), mm) if x is not None))
    if geo:
        out.append("\\geometry{" + ",".join(geo) + "}")
    f, o = _font_ok(s.get("font")), _font_ok(s.get("original-font"))
    miss = lambda x: f"{{\\typeout{{page_setup: the font {x} is not installed; the house font is used}}}}"  # noqa: E731
    if f:
        out.append(f"\\IfFontExistsTF{{{f}}}{{\\setmainfont{{{f}}}}}{miss(f)}")
    if o:
        fam = f"\\{original}font" if original else "\\facingoriginalfont"
        out.append(f"\\IfFontExistsTF{{{o}}}{{\\newfontfamily{fam}{{{o}}}[Ligatures=TeX]}}{miss(o)}")
    elif f and original == "greek":                # a text font without polytonic Greek: the original gets one that has it
        tail = ""
        for g in ("GFS Didot", "EB Garamond", "Brill", "FreeSerif"):
            tail += f"\\IfFontExistsTF{{{g}}}{{\\newfontfamily\\greekfont{{{g}}}[Ligatures=TeX]}}{{"
        out.append("\\begingroup\\normalfont\\iffontchar\\font\"1F00 \\gdef\\facing@nogreek{0}\\else\\gdef\\facing@nogreek{1}\\fi\\endgroup")
        out.append("\\if1\\facing@nogreek " + tail + "}" * 4 + f"\\else\\newfontfamily\\greekfont{{{f}}}[Ligatures=TeX]\\fi")   # (named even so: polyglossia stops on fonts that do not declare Greek)
    sz, fz, ls = points(s.get("size")), points(s.get("footnote-size")), spacing(s.get("line-spacing"))
    if sz:
        out.append(f"\\AtBeginDocument{{\\renewcommand\\normalsize{{\\@setfontsize\\normalsize{{{_n(sz)}}}{{{_n(sz * 1.2)}}}}}\\normalsize}}")
    if fz:
        out.append(f"\\AtBeginDocument{{\\renewcommand\\footnotesize{{\\@setfontsize\\footnotesize{{{_n(fz)}}}{{{_n(fz * 1.2)}}}}}}}")
    oz = points(s.get("original-size"))
    if oz:                                         # the lines keep their distance, so that the two sides stay level
        out.append(f"\\newcommand{{\\facingoriginalsize}}{{\\fontsize{{{_n(oz)}}}{{\\f@baselineskip}}\\selectfont}}")
    if ls:
        out.append("\\usepackage{setspace}")
        out.append(f"\\AtBeginDocument{{\\setstretch{{{_n(1 + (ls - 1) * 0.5 / 0.75 if ls > 1 else ls)}}}}}")
    out.append("\\makeatother")
    return "\n".join(out) + "\n"


def rewrite_pdf_yaml(src: str, s: dict, tex_rel: str) -> str:
    sz = points(s.get("size"))
    if sz:                                         # the class option too, so \small, \large ... follow
        near = min((10, 11, 12), key=lambda x: abs(x - sz))
        src = re.sub(r"(?m)^(\s+)fontsize:.*$", lambda m: f"{m.group(1)}fontsize: {near}pt", src) if re.search(r"(?m)^\s+fontsize:", src) else src
    pv = str(s.get("paper") or "").strip().lower().replace("us letter", "letter")
    if pv in ("a4", "a5", "b5", "letter", "legal") and re.search(r"(?m)^\s+papersize:", src):
        src = re.sub(r"(?m)^(\s+)papersize:.*$", lambda m: f"{m.group(1)}papersize: {pv}", src)
    line = "    - \\input{" + tex_rel + "}\n"
    if line in src:
        return src
    m = re.search(r"(?m)^  header-includes:\n((?:    - .*\n)*)", src)
    if m:
        return src[:m.end()] + line + src[m.end():]
    if re.search(r"(?m)^variables:\n", src):
        return re.sub(r"(?m)^variables:\n", lambda m: "variables:\n  header-includes:\n" + line, src, count=1)
    return src.rstrip("\n") + "\nvariables:\n  header-includes:\n" + line


# -------------------------------------------------------------------------------------------------- Typst ---
# The PDF is made with Typst when it can be: a second or so instead of LaTeX's half a minute. LaTeX stays for what
# Typst cannot do here: a translation's facing pages (reledmac), a chosen look or press template (LaTeX files), and a
# project that asks for it (page: pdf: engine: latex). If Typst is missing or a Typst build fails, the build uses LaTeX
# (the Makefile falls back to pdf-latex.yaml, written beside the Typst pdf.yaml).
ENGINE_DIR = Path(__file__).resolve().parents[2]
TYPST_PAPERS = {"a4": "a4", "a5": "a5", "b5": "iso-b5", "letter": "us-letter", "us letter": "us-letter", "legal": "us-legal"}
TYPST_MARGINS = {"top": 27, "bottom": 27, "left": 35, "right": 35}                                 # style/preamble.tex's own


def typst_available() -> bool:
    import shutil
    return bool(shutil.which("typst"))


def pdf_engine(root: Path, cfg: dict, pdf_yaml: str) -> str:
    """"typst" or "latex" for this project's PDF."""
    want = str(for_output(cfg, "pdf").get("engine") or "").strip().lower()
    if want == "latex":
        return "latex"
    try:
        kind = re.search(r"(?m)^type:\s*(\w+)", (Path(root) / "project.yaml").read_text(encoding="utf-8"))
    except OSError:
        kind = None
    if kind and kind.group(1) == "facing":
        return "latex"
    if re.search(r"(?m)^template:", pdf_yaml):                                 # a LaTeX template chosen for this build
        return "latex"
    inputs = re.findall(r"\\input\{([^}]*)\}", pdf_yaml)
    if any(i != "style/preamble.tex" for i in inputs):                         # a look, or the page settings' LaTeX
        return "latex"
    if not (ENGINE_DIR / "style-default" / "typst" / "house.typst").exists() or not typst_available():
        return "latex"
    return "typst"


def typst_leading(sz: float | None, ls: float | None) -> float:
    """The space between lines (em; a line of text is 1em high in house.typst) that puts them as far apart as the LaTeX
    build does: its baseline, 1.2 of the type size (13.6 on 11 in the house style), times the stretch pdf_tex sets."""
    stretch = 1.07 if not ls else 1 + (ls - 1) * 0.5 / 0.75 if ls > 1 else ls      # 1.07: style/preamble.tex
    return round((1.2 if sz else 13.6 / 11) * stretch - 1, 3)


def typst_yaml(src: str, s: dict) -> str:
    """The house PDF defaults made into a Typst build: the house template in Typst, the page settings as its variables."""
    tpl = ENGINE_DIR / "style-default" / "typst" / "house.typst"
    flt = ENGINE_DIR / "style-default" / "filters" / "typst-house.lua"
    out = re.sub(r"(?m)^pdf-engine:.*$", "pdf-engine: typst", src) if re.search(r"(?m)^pdf-engine:", src) else "pdf-engine: typst\n" + src
    out = re.sub(r"(?m)^to:.*$", "to: typst-citations", out) if re.search(r"(?m)^to:", out) else "to: typst-citations\n" + out
    out = re.sub(r"(?m)^  header-includes:\n(?:    - .*\n)*", "", out)        # the LaTeX preamble
    out = re.sub(r"(?m)^  (indent|fontsize|papersize|geometry|linestretch|documentclass|classoption):.*\n", "", out)
    out = "template: " + str(tpl) + "\n" + out
    # the filter that hands the marked blocks to the template, last (after citeproc has made the references)
    m = re.search(r"(?m)^filters:\n((?:  - .*\n)*)", out)
    line = "  - " + str(flt) + "\n"
    out = (out[:m.end()] + line + out[m.end():]) if m else out.rstrip("\n") + "\nfilters:\n" + line
    out = running_filter(out, s, always=True)
    v = {}
    pv = str(s.get("paper") or "").strip().lower()
    if pv in TYPST_PAPERS:
        v["papersize"] = TYPST_PAPERS[pv]
    elif paper_mm(pv):
        w, h = paper_mm(pv)
        v["pagewidth"], v["pageheight"] = f"{_n(w)}mm", f"{_n(h)}mm"
    else:
        v["papersize"] = "a4"
    mm = {**TYPST_MARGINS, **margin_sides(s.get("margins"))}
    v["margin"] = "(" + ", ".join(f"{k}: {_n(x)}mm" for k, x in mm.items()) + ")"
    if (s.get("font") or "").strip() and re.fullmatch(r"[\w .\-&+']+", s["font"].strip()):
        v["mainfont"] = s["font"].strip()
    sz, fz, ls = points(s.get("size")), points(s.get("footnote-size")), spacing(s.get("line-spacing"))
    v["fontsize"] = f"{_n(sz)}pt" if sz else "11pt"
    if fz:
        v["footnote-size"] = f"{_n(fz)}pt"
    v["leading"] = f"{_n(typst_leading(sz, ls))}em"
    if s.get("running-head-place") in PLACES:
        v["ve-runhead-place"] = s["running-head-place"]
    if re.search(r"(?m)^number-sections:\s*true", out):
        v["section-numbering"] = "1.1"
    out = re.sub(r"(?m)^number-sections:.*\n", "", out)
    block = "".join(f"  {k}: \"{val}\"\n" for k, val in v.items())
    if re.search(r"(?m)^variables:\n", out):
        out = re.sub(r"(?m)^variables:\n", lambda m_: "variables:\n" + block, out, count=1)
    else:
        out = out.rstrip("\n") + "\nvariables:\n" + block
    return out


# --------------------------------------------------------------------------------------------------- Word ---

def _style(xml: str, sid: str, fn) -> str:
    m = re.search(rf'<w:style [^>]*w:styleId="{sid}"[^>]*>.*?</w:style>', xml, re.S)
    return xml if not m else xml[:m.start()] + fn(m.group(0)) + xml[m.end():]


def _ensure(block: str, tag: str) -> str:
    if f"<w:{tag}>" in block:
        return block
    if f"<w:{tag}/>" in block:
        return block.replace(f"<w:{tag}/>", f"<w:{tag}></w:{tag}>")
    if tag == "pPr":
        m = re.search(r"<w:rPr>", block)
        return block[:m.start()] + "<w:pPr></w:pPr>" + block[m.start():] if m else block.replace("</w:style>", "<w:pPr></w:pPr></w:style>")
    return block.replace("</w:style>", f"<w:{tag}></w:{tag}></w:style>")


def _sz(b: str, hp: int) -> str:
    b = _ensure(b, "rPr")
    for t in ("sz", "szCs"):
        b = re.sub(rf'<w:{t} w:val="\d+"/>', f'<w:{t} w:val="{hp}"/>', b) if f"<w:{t} " in b else b.replace("</w:rPr>", f'<w:{t} w:val="{hp}"/></w:rPr>', 1)
    return b


def _line(b: str, line: int) -> str:
    b = _ensure(b, "pPr")
    m = re.search(r"<w:spacing[^>]*/>", b)
    attrs = dict(re.findall(r'w:(\w+)="([^"]*)"', m.group(0))) if m else {}
    attrs.update(line=str(line), lineRule="auto")
    tag = "<w:spacing " + " ".join(f'w:{k}="{v}"' for k, v in attrs.items()) + "/>"
    return b.replace(m.group(0), tag, 1) if m else b.replace("<w:pPr>", "<w:pPr>" + tag, 1)


def _body_indent(x: str) -> str:
    """Body Text gets Normal's first-line indent written into its own style. It inherits it anyway, but Word does not
    always follow the inheritance (a body paragraph then comes out flush, like the first one after a heading)."""
    m = re.search(r'<w:style [^>]*w:styleId="Normal".*?</w:style>', x, re.S)
    ind = re.search(r'<w:ind [^>]*w:firstLine="(\d+)"[^>]*/>', m.group(0)) if m else None
    if not ind or ind.group(1) == "0":
        return x

    def put(b: str) -> str:
        if "<w:ind " in b:
            return b
        b = _ensure(b, "pPr")
        return b.replace("</w:pPr>", f'<w:ind w:firstLine="{ind.group(1)}"/></w:pPr>', 1)
    return _style(x, "BodyText", put)


def make_reference(data: bytes, s: dict) -> bytes:
    """The reference .docx with the font, sizes, line spacing and page of `s`."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    styles = zin.read("word/styles.xml").decode("utf-8")
    m = re.search(r'<w:style [^>]*w:styleId="Normal".*?</w:style>', styles, re.S)
    old_font = (re.search(r'w:ascii="([^"]+)"', m.group(0)) or [None, ""])[1] if m else ""
    font = (s.get("font") or "").strip()
    font = font if re.fullmatch(r"[\w .\-&+']+", font) else ""
    sz, fz, ls = points(s.get("size")), points(s.get("footnote-size")), spacing(s.get("line-spacing"))
    pm, mm = paper_mm(s.get("paper")), margin_sides(s.get("margins"))
    tw = lambda x: round(x / 25.4 * 1440)  # noqa: E731  (mm -> twentieths of a point)
    out = io.BytesIO()
    zout = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED)
    for item in zin.infolist():
        d = zin.read(item.filename)
        name = item.filename
        if name == "word/styles.xml" or re.fullmatch(r"word/(header|footer)\d*\.xml", name):
            x = d.decode("utf-8")
            if font:
                x = x.replace(f'"{old_font}"', f'"{font}"') if old_font else x
                if name == "word/styles.xml":
                    x = _style(x, "Normal", lambda b: re.sub(r"<w:rFonts [^>]*/>", f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>', b)
                               if "<w:rFonts " in b else _ensure(b, "rPr").replace("<w:rPr>", f'<w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>', 1))
            if name == "word/styles.xml":
                if sz:
                    x = _style(x, "Normal", lambda b: _sz(b, round(sz * 2)))
                    x = re.sub(r'(<w:rPrDefault>.*?)<w:sz w:val="\d+"/><w:szCs w:val="\d+"/>', lambda m: m.group(1) + f'<w:sz w:val="{round(sz * 2)}"/><w:szCs w:val="{round(sz * 2)}"/>', x, count=1, flags=re.S)
                if fz:
                    x = _style(x, "FootnoteText", lambda b: _sz(b, round(fz * 2)))
                if ls:
                    x = _style(x, "Normal", lambda b: _line(b, round(ls * 240)))
                for name_ in ("AfterQuote", "AfterTable"):       # running text too, but these carry a size and spacing of their own
                    if sz:
                        x = _style(x, name_, lambda b: _sz(b, round(sz * 2)))
                    if ls:
                        x = _style(x, name_, lambda b: _line(b, round(ls * 240)))
                x = _body_indent(x)
            d = x.encode("utf-8")
        elif name == "word/document.xml" and (pm or mm):
            x = d.decode("utf-8")
            sect = list(re.finditer(r"<w:sectPr\b.*?</w:sectPr>", x, re.S))
            if sect:
                sp = sect[-1].group(0)
                if pm:
                    sp = re.sub(r"<w:pgSz[^>]*/>", "", sp)
                    sp = re.sub(r"(<w:pgMar)", f'<w:pgSz w:w="{tw(pm[0])}" w:h="{tw(pm[1])}"/>\\1', sp, count=1) if "<w:pgMar" in sp else sp.replace("</w:sectPr>", f'<w:pgSz w:w="{tw(pm[0])}" w:h="{tw(pm[1])}"/></w:sectPr>')
                if mm:
                    was = dict(re.findall(r'w:(\w+)="([^"]*)"', (re.search(r"<w:pgMar[^>]*/>", sp) or [""])[0]))
                    side = {k: tw(mm[k]) if k in mm else was.get(k, 1440) for k in ("top", "bottom", "left", "right")}
                    mar = "<w:pgMar " + " ".join(f'w:{k}="{x}"' for k, x in side.items()) + ' w:header="567" w:footer="567" w:gutter="0"/>'
                    sp = re.sub(r"<w:pgMar[^>]*/>", mar, sp) if "<w:pgMar" in sp else sp.replace("</w:sectPr>", mar + "</w:sectPr>")
                x = x[:sect[-1].start()] + sp + x[sect[-1].end():]
            d = x.encode("utf-8")
        zout.writestr(item, d)
    zout.close()
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ prepare ---

def set_numbering(src: str, s: dict) -> str:
    """The defaults file's number-sections, when page: says numbered-headings."""
    nh = numbered(s.get("numbered-headings"))
    if nh is None:
        return src
    line = "number-sections: " + ("true" if nh else "false")
    if re.search(r"(?m)^number-sections:", src):
        return re.sub(r"(?m)^number-sections:.*$", line, src)
    return line + "\n" + src


def _write_if_changed(p: Path, data: bytes) -> None:
    try:
        if p.read_bytes() == data:
            return
    except OSError:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def prepare(root: Path, defaults_rel: str, out_rel: str) -> str:
    """Copies of the defaults files in `defaults_rel` with the page settings in, in `out_rel`; returns out_rel, or ""
    when the defaults can be used as they are (LaTeX, no page settings, and highlight.lua among the filters)."""
    root = Path(root)
    cfg = read(root)
    src_dir = root / defaults_rel
    if not src_dir.is_dir():
        return ""
    pdf_src = (src_dir / "pdf.yaml").read_text(encoding="utf-8") if (src_dir / "pdf.yaml").is_file() else ""
    typst = bool(pdf_src) and pdf_engine(root, cfg, pdf_src) == "typst"
    if not typst and highlight_filter(pdf_src) == pdf_src and not any(for_output(cfg, w) for w in ("pdf", "word")):
        return ""
    out = root / out_rel
    pdf_s, word_s = for_output(cfg, "pdf"), for_output(cfg, "word")
    pdf_s.pop("engine", None)
    tex_rel = f"{out_rel}/page.tex"
    _write_if_changed(root / tex_rel, pdf_tex(pdf_s).encode("utf-8"))
    for f in sorted(src_dir.glob("*.yaml")):
        s = f.read_text(encoding="utf-8")
        if f.name.startswith("pdf"):
            s = highlight_filter(s)
        if f.name == "pdf.yaml" and typst:
            latex = running_filter(set_numbering(rewrite_pdf_yaml(s, pdf_s, tex_rel), pdf_s), pdf_s) if pdf_s else s
            _write_if_changed(out / "pdf-latex.yaml", latex.encode("utf-8"))   # the fallback when Typst fails
            s = typst_yaml(set_numbering(s, pdf_s), pdf_s)
        elif f.name.startswith("pdf") and pdf_s:
            s = running_filter(set_numbering(rewrite_pdf_yaml(s, pdf_s, tex_rel), pdf_s), pdf_s)
        elif f.name.startswith("docx") and word_s:
            ref = (re.search(r"(?m)^reference-doc:\s*(\S+)", s) or [None, "style/reference.docx"])[1].strip("'\"")
            refp = root / ref
            if refp.is_file():
                new_rel = f"{out_rel}/{Path(ref).stem}-page.docx"
                _write_if_changed(root / new_rel, make_reference(refp.read_bytes(), word_s))
                s = re.sub(r"(?m)^reference-doc:.*$", "reference-doc: " + new_rel, s) if re.search(r"(?m)^reference-doc:", s) else "reference-doc: " + new_rel + "\n" + s
            s = running_filter(set_numbering(s, word_s), word_s)
        _write_if_changed(out / f.name, s.encode("utf-8"))
    return out_rel


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--defaults", default="style/defaults", help="the defaults folder the build would use")
    ap.add_argument("--out", default="build/_page/defaults", help="where the copies go (relative to the project)")
    ap.add_argument("--check", action="store_true", help="only say what in project.yaml `page:` cannot be used")
    a = ap.parse_args()
    root = Path(os.environ.get("VOLUME_ROOT") or ".")
    if a.check:
        for p in problems(read(root)):
            print(p)
        return 0
    for p in problems(read(root)):
        print("page_setup: " + p, file=sys.stderr)
    print(prepare(root, a.defaults.rstrip("/"), a.out.rstrip("/")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
