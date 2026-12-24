"""exportfmt.py --- the export formats beyond the PDF and the Word file: OpenDocument (.odt), EPUB, a web page (HTML),
LaTeX source, JATS XML and Markdown with the citations filled in.

Each is one pandoc call with the house style's own filter chain (citations, comments, suggestions, keywords,
the reference list), so the text comes out as it does in the PDF and the Word file. The defaults file is the house
style's docx.yaml (pdf.yaml for a whole LaTeX document) with its output format changed and the Word-only lines
taken out; it is written to build/layout/<chapter>-<format>.yaml for each export.

    FORMATS                         key -> label, group (pages | screen | source), output path pattern
    OPTIONS                         key -> {option: (allowed values...)}, the first value the default
    command(root, cid, fmt, o, csl, noabstract) -> (command, output path, title)

Layout's "Reading" settings (EPUB and the web page) become a small style sheet: font, size and line length.
"""
from __future__ import annotations

import re
from pathlib import Path

import paths as P

FORMATS = {
    "odt": ("OpenDocument (.odt)", "pages", "build/odt/{c}.odt"),
    "epub": ("EPUB", "screen", "build/epub/{c}.epub"),
    "html": ("Web page", "screen", "build/html/{c}.html"),
    "latex": ("LaTeX source", "source", "build/latex/{c}.tex"),
    "jats": ("JATS XML", "source", "build/jats/{c}.xml"),
    "md": ("Markdown", "source", "build/md/{c}.md"),
}
OPTIONS = {
    "odt": {},                      # the clean text: pandoc cannot write comments into .odt (Word files carry them)
    "epub": {"split": ("1", "2"), "version": ("3", "2")},
    "html": {"make": ("file", "folder"), "maths": ("mathjax", "plain")},
    "latex": {"make": ("document", "body"), "cites": ("written", "biblatex")},
    "jats": {"tags": ("archiving", "publishing", "articleauthoring")},
    "md": {"flavour": ("pandoc", "commonmark", "gfm"), "comments": ("remove", "keep")},
}
READING = {"font": ("serif", "sans"), "size": ("m", "s", "l"), "width": ("m", "n", "w"), "notes": ("section", "document"),
           "toc": ("yes", "no")}
_FONTS = {"serif": "'Iowan Old Style', 'Palatino Linotype', Georgia, serif", "sans": "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"}
_SIZE = {"s": "1em", "m": "1.1em", "l": "1.25em"}
_WIDTH = {"n": "32em", "m": "38em", "w": "46em"}


def output(fmt: str, cid: str) -> str:
    return FORMATS[fmt][2].format(c=cid)


def pick(fmt: str, o: dict) -> dict:
    """The options for one format, each one of its allowed values (anything else: the default)."""
    allowed = dict(OPTIONS.get(fmt, {}))
    if FORMATS[fmt][1] == "screen":
        allowed.update(READING)
    return {k: (o.get(k) if o.get(k) in vals else vals[0]) for k, vals in allowed.items()}


def _defaults(root: Path, cid: str, fmt: str, base: str, to: str, drop: tuple = (), standalone: bool = True) -> str:
    """The house style's defaults file, made for another output: `to:` changed, Word-only lines (and `drop`) gone."""
    text = (root / base).read_text(encoding="utf-8")
    out = []
    for ln in text.splitlines():
        key = re.match(r"^([A-Za-z-]+):", ln)
        if key:
            k = key.group(1)
            if k in ("reference-doc", "to", "pdf-engine") or (k == "standalone" and not standalone):
                continue
        if any(d in ln for d in drop):
            continue
        out.append(ln)
    out.append(f"to: {to}")
    d = root / "build" / "layout"
    d.mkdir(parents=True, exist_ok=True)
    rel = f"build/layout/{cid}-{fmt}.yaml"
    (root / rel).write_text("\n".join(out) + "\n", encoding="utf-8")
    return rel


def _css(root: Path, cid: str, o: dict) -> str:
    rel = f"build/layout/{cid}-reading.css"
    (root / rel).write_text(
        "body{font-family:" + _FONTS[o["font"]] + ";font-size:" + _SIZE[o["size"]] + ";line-height:1.55;max-width:" + _WIDTH[o["width"]] +
        ";margin:0 auto;padding:2em 1.2em;color:#1B2228;hyphens:auto}\n"
        "h1,h2,h3{line-height:1.25}blockquote{margin:1em 0 1em 1.5em}a{color:#1F5C73}"
        "#contents ul{list-style:none;padding-left:0}#contents ul ul{padding-left:1.5em}#contents a{color:inherit;text-decoration:none}#contents a:hover{color:#1F5C73;text-decoration:underline}"
        "section.footnotes{font-size:.88em;border-top:1px solid #ddd;margin-top:2em}img{max-width:100%}\n", encoding="utf-8")
    return rel


def _has_contents(root: Path, src: str) -> bool:
    import reader as RD
    try:
        return bool(RD.CONTENTS_RE.search((root / src).read_text(encoding="utf-8")))
    except OSError:
        return False


def _md_template(root: Path, cid: str) -> str:
    """A Markdown template that puts the title and the authors' names on top (the rest of the front matter is in the text)."""
    rel = f"build/layout/{cid}-markdown.tpl"
    (root / "build" / "layout").mkdir(parents=True, exist_ok=True)
    (root / rel).write_text("$if(title)$# $title$\n\n$endif$$if(author)$$for(author)$$if(author.name)$$author.name$$else$$author$$endif$$sep$; $endfor$\n\n$endif$$body$\n", encoding="utf-8")
    return rel


def command(root: Path, cid: str, fmt: str, o: dict, csl: str, noabstract: bool, tpl: str | None = None) -> tuple[list[str], str, str]:
    if fmt not in FORMATS:
        raise ValueError("unknown export")
    import templates as TP
    o = pick(fmt, o)
    folder = TP.with_page(root, tpl or "style/defaults")
    word = folder + "/docx.yaml"
    src = P.chapter_rel(root, cid)
    out = output(fmt, cid)
    (root / Path(out).parent).mkdir(parents=True, exist_ok=True)
    mode = "clean"
    extra: list[str] = []
    if fmt == "odt":
        defaults = _defaults(root, cid, fmt, word, "odt")
        if (root / "style" / "reference.odt").exists():
            extra += ["--reference-doc", "style/reference.odt"]
    elif fmt in ("epub", "html"):
        defaults = _defaults(root, cid, fmt, word, ("epub3" if o["version"] == "3" else "epub2") if fmt == "epub" else "html5")
        extra += ["--css", _css(root, cid, o), "--reference-location", o["notes"]]
        if o["toc"] == "yes" and not _has_contents(root, src):         # the text has its own (contents.lua)
            extra += ["--toc"]
        if fmt == "epub":
            extra += ["--split-level", o["split"]]
            cover = root / "style" / "cover.jpg"
            if cover.exists():
                extra += ["--epub-cover-image", "style/cover.jpg"]
        else:
            extra += ["--embed-resources"] if o["make"] == "file" else ["--extract-media", f"build/html/{cid}-media"]
            if o["maths"] == "mathjax":
                extra += ["--mathjax"]
    elif fmt == "latex":
        drop = ("keywordbib.lua", "typedbib.lua", "footnote-citation-brackets.lua") if o["cites"] == "biblatex" else ()
        if o["make"] == "document":
            pdf = folder + "/pdf.yaml"
            if (root / folder / "pdf-latex.yaml").exists() and "\npdf-engine: typst" in "\n" + (root / pdf).read_text(encoding="utf-8"):
                pdf = folder + "/pdf-latex.yaml"                          # pdf.yaml is the Typst build then
            defaults = _defaults(root, cid, fmt, pdf if (root / pdf).exists() else word, "latex", drop)
        else:
            defaults = _defaults(root, cid, fmt, word, "latex", drop, standalone=False)
        if o["cites"] == "biblatex":
            extra += ["--biblatex"]
    elif fmt == "jats":
        defaults = _defaults(root, cid, fmt, word, "jats_" + o["tags"])
    else:   # md
        to = {"pandoc": "markdown-citations", "commonmark": "commonmark_x", "gfm": "gfm"}[o["flavour"]]
        defaults = _defaults(root, cid, fmt, word, to)
        extra += ["--standalone", "--template", _md_template(root, cid)]
        mode = "internal" if o["comments"] == "keep" else "clean"
        extra += ["--lua-filter", str(Path(__file__).resolve().parent / "engine" / "style-default" / "filters" / "drop-raw-tex.lua")]
    if mode == "clean":                                               # Markdown can keep them; nothing else can
        extra += ["--lua-filter", str(Path(__file__).resolve().parent / "engine" / "style-default" / "filters" / "drop-review.lua")]
    cmd = ["pandoc", src, "--defaults", defaults, "-M", "commentmode=" + mode] + extra
    if csl:
        cmd += ["--csl", csl]
    if noabstract:
        cmd += ["-M", "noabstract=true"]
    return cmd + ["-o", out], out, f"{FORMATS[fmt][0]} — {cid}"
