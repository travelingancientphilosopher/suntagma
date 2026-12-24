#!/usr/bin/env python3
"""
facing_pdf.py --- the PDF of a facing translation: the original on the left page, the translation on the right,
kept in step paragraph by paragraph (LaTeX reledmac + reledpar), with the one-language chapters (introduction,
commentary, appendices) and the generated ones (bibliography, index locorum) in the order of contents.yaml.

    python3 facing_pdf.py [--out build/pdf/<name>.pdf] [--tex-only]

Each side file goes through pandoc once (style/filters/facing-tex.lua), which gives one chunk of LaTeX per id. Rows
are paired by id (facing_model.align); each row is one \\pstart...\\pend on each page, so reledpar keeps the two
pages level; a row missing on one side leaves a blank there. A link to an id in a chapter ([1.3a](#1.3a)) prints as
the id with its page and line in the text, and goes into the index locorum.

Layout choices (project.yaml, the app's Layout page):
    facing-pages:        facing (left and right pages) | columns (two columns on each page)
    facing-linenumbers:  left (the original only) | both | none
    facing-ids:          margin | inline | hidden
    facing-linecount:    page | section | through (where the line numbers start again)
    facing-lineevery: 5 (every how many lines there is a number)
    facing-sectionspace: none | small | line | 0.75 (lines) | 4mm (the space before each section, the same on both sides)
    facing-titles: bold | italic | bolditalic | plain (a section's title)
    facing-edges: justified | ragged
    facing-headers: top (titles and page numbers) | split (titles at the top, numbers at the foot) | foot (numbers only) | none
    facing-edition:      margin | inline | hidden (another edition's page and line numbers, [W 24.5]{.ed} in the text)
Paper, fonts, sizes, spacing and margins come from project.yaml `page:` (page_setup.facing_tex), on top of
style/facing-preamble.tex (the engine's default when a project has none).

    --part text/01-name [--from 1 --to 22]     one part, or some of its sections, instead of the book
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import facing_model as FM  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "export"))
import page_setup as PS  # noqa: E402

ENGINE_STYLE = Path(__file__).resolve().parents[2] / "style-default"
FROM = "markdown+smart+footnotes+fenced_divs+bracketed_spans+mark"
BLOCK_RE = re.compile(r"^%%FACING-BLOCK (\S+) ([ph])( u)?\n(.*?)\n%%FACING-END$", re.S | re.M)
POLY = {"grc": ("greek", "variant=ancient"), "el": ("greek", ""), "la": ("latin", ""), "de": ("german", ""),
        "fr": ("french", ""), "it": ("italian", ""), "es": ("spanish", ""), "en": ("english", "")}


def style_file(root: Path, rel: str) -> Path:
    """The project's own style/<rel>, else the engine's default."""
    p = root / "style" / rel
    return p if p.exists() else ENGINE_STYLE / rel


def pandoc_common(root: Path, st: dict) -> list[str]:
    args = ["--wrap=none"]
    bib = root / st["bibliography"]
    if bib.exists() and bib.stat().st_size:
        args += ["--citeproc", f"--bibliography={bib}", "-M", "suppress-bibliography=true"]
        csl = root / st["csl"] if st.get("csl") else None
        if csl and csl.exists():
            args.append(f"--csl={csl}")
    return args


def run_pandoc(args: list[str], cwd: Path) -> str:
    r = subprocess.run(["pandoc", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit(f"pandoc failed: {' '.join(args)}\n{r.stderr}")
    if r.stderr.strip():
        print(r.stderr.strip(), file=sys.stderr)
    return r.stdout


def ed_tex(text: str, st: dict, side: str) -> str:
    """Another edition's numbers as LaTeX: a bar where its page begins and the number in the margin, or small in the text."""
    raw = lambda s: f"`{s}`{{=latex}}"  # noqa: E731
    how = st["edition"]
    if how == "hidden":
        return FM.ed_replace(text, lambda p: "", lambda n: "")
    if how == "inline":
        return FM.ed_replace(text, lambda p: raw(f"\\facingedinline{{{tex_esc(p)}}}"), lambda n: raw(f"\\facingedinline{{{n}}}"), True)
    return FM.ed_replace(text, lambda p: raw(f"\\facingedpage{side}{{{tex_esc(p)}}}"), lambda n: raw(f"\\facingedline{side}{{{n}}}"))


def side_chunks(root: Path, st: dict, path: Path, side: str, keep: set | None = None) -> dict:
    """id -> (kind, latex, untranslated) for one side file (only the blocks in `keep`, when given)."""
    if not path.exists():
        return {}
    text = FM.only_blocks(FM.read_side(path), keep) if keep is not None else path.read_text(encoding="utf-8")
    src = root / "build" / "facing" / ("_" + path.name)
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(ed_tex(text, st, side), encoding="utf-8")
    out = run_pandoc([str(src), "-f", FROM, "-t", "latex", *pandoc_common(root, st), "-M", f"facing-side={side}",
                      f"--lua-filter={style_file(root, 'filters/facing-tex.lua')}"], root)
    if side == "left" and st["left"] in ("grc", "el"):
        out = out.replace("\u00b7", "\\facinganoteleia{}")
    return {m.group(1): (m.group(2), m.group(4).strip(), bool(m.group(3))) for m in BLOCK_RE.finditer(out)}


def tex_esc(s: str) -> str:
    return re.sub(r"([_#%&$])", r"\\\1", s)


def head_tex(s: str) -> str:
    """A title at the head of a page. A page can be set while the original's font is on, and that may have no Latin letters."""
    return tex_esc(s) if re.search(r"[\u0370-\u03ff\u1f00-\u1fff\u0590-\u08ff]", s) else "\\facingmain " + tex_esc(s)


def lang_cmd(code: str) -> str:
    p = POLY.get(code)
    return f"\\selectlanguage{{{p[0]}}}" if p else ""


def part_tex(root: Path, st: dict, entry: FM.Entry, first: str = "", last: str = "", alone: bool = False) -> str:
    lf, rf = FM.part_files(root, entry.target, st)
    left, right = FM.read_side(lf), FM.read_side(rf)
    rows = FM.row_range(FM.align(left, right), first, last)
    keep = {r.id for r in rows} if first or last else None
    L, R = side_chunks(root, st, lf, "left", keep), side_chunks(root, st, rf, "right", keep)
    lnum, ids = st["linenumbers"], st["ids"]

    gap = section_gap(st["sectionspace"])

    def one(row, chunks, which):
        # reledpar's second optional argument: what comes before the chunk. Its two columns share one, so the left has it
        two = st["pages"] != "facing"
        before = ("\\facingkeepcolumns" if two else "") + (f"\\vspace{{{gap}}}" if gap else "")
        sp = f"[][{before}]" if before and row is not rows[0] and (which == "left" or not two) else ""
        end = "\\pend" if two or row is rows[-1] else "\\pend[][\\facingkeep]"       # no title alone at the foot of a page
        c = chunks.get(row.id)
        body = c[1].replace("{\\bfseries ", "{\\facingtitle ") if c and c[1] else "\\mbox{}"      # (facing-tex.lua, of which projects have their own copy)
        if row.kind == "h":
            return f"\\pstart{sp}\\noindent\\hspace*{{\\fill}}{{\\large {body}}}\\hspace*{{\\fill}}{end}"
        lab = ""
        if which == "left" or (which == "right" and row.id not in L):
            lab = f"\\edlabel{{fp:{row.id}}}"
        num = ""
        if c and c[1] and ids == "margin":
            num = f"\\facingid{which}{{{tex_esc(row.id)}}}"
        elif c and c[1] and ids == "inline":
            num = f"\\facingidinline{{{tex_esc(row.id)}}}"
        return f"\\pstart{sp}{lab}{num}{body}{end}"

    title = FM.part_title(root, entry)
    lt = left.meta.get("title") or title
    rt = right.meta.get("title") or title
    out = ["" if alone else "\\cleardoublepage" if st["pages"] == "facing" else "\\clearpage",
           f"\\addcontentsline{{toc}}{{chapter}}{{{tex_esc(title)}}}",
           f"\\markboth{{{head_tex(lt)}}}{{{head_tex(rt)}}}"]
    env = "pages" if st["pages"] == "facing" else "pairs"
    out.append(f"\\facingnumbers{{{0 if lnum == 'none' else 1}}}{{{1 if lnum == 'both' else 0}}}")
    out.append(f"\\begin{{{env}}}")
    for which, chunks, code in (("left", L, st["left"]), ("right", R, st["right"])):
        out.append("\\begin{Leftside}" if which == "left" else "\\begin{Rightside}")
        out.append(lang_cmd(code))
        if which == "left" and code not in POLY:
            out.append("\\ifcsname facingoriginalfont\\endcsname\\facingoriginalfont\\fi")
        if which == "left":
            out.append("\\ifcsname facingoriginalsize\\endcsname\\facingoriginalsize\\fi")
        if st["edges"] == "ragged":
            out.append("\\rightskip=0pt plus 3em\\relax\\hyphenpenalty=1000\\relax")
        out.append("\\beginnumbering")
        out += [one(r, chunks, which) for r in rows]
        out.append("\\endnumbering")
        out.append("\\end{Leftside}" if which == "left" else "\\end{Rightside}")
    out.append(f"\\end{{{env}}}")
    notes = any(re.search(r"\\(facingnote|[A-E]?footnote)\b", c[1]) for c in R.values())
    out.append(f"\\facingtitles{{{0 if notes else 1}}}\\Pages" if env == "pages" else "\\Columns")
    out.append(lang_cmd("en") or "\\selectlanguage{english}")
    return "\n".join(out)


def chapter_tex(root: Path, st: dict, entry: FM.Entry, ids_file: Path) -> str:
    p = root / entry.target
    if not p.exists():
        return f"% {entry.target}: no such file"
    text = p.read_text(encoding="utf-8")
    meta = {}
    m = FM.FM_RE.match(text)
    if m:
        meta = FM._flat_yaml(m.group(1))
    title = meta.get("title") or p.stem.replace("-", " ").capitalize()
    body = run_pandoc([str(p), "-f", FROM, "-t", "latex", "--top-level-division=section", *pandoc_common(root, st),
                       "-M", "facing-side=chapter", "-M", f"facing-ids={ids_file}",
                       f"--lua-filter={style_file(root, 'filters/facing-tex.lua')}"], root)
    body = re.sub(r"\\(section|subsection|subsubsection)\{", r"\\\1*{", body)   # the book's chapters are unnumbered
    return f"\\chapter*{{{tex_esc(title)}}}\n\\addcontentsline{{toc}}{{chapter}}{{{tex_esc(title)}}}\n\\markboth{{{tex_esc(title)}}}{{{tex_esc(title)}}}\n{body}"


def cited_keys(root: Path, st: dict, files: list[Path]) -> list[str]:
    bib = root / st["bibliography"]
    try:
        known = set(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", bib.read_text(encoding="utf-8")))
    except OSError:
        return []
    keys = []
    for f in files:
        try:
            t = f.read_text(encoding="utf-8")
        except OSError:
            continue
        t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
        for k in re.findall(r"(?<![\w.])@([\w][\w:.#$%&\-+?<>~/]*[\w])", t):
            if k in known and k not in keys:
                keys.append(k)
    return keys


def bibliography_tex(root: Path, st: dict, files: list[Path]) -> str:
    keys = cited_keys(root, st, files)
    if not keys:
        return "% bibliography: nothing cited"
    stub = "---\nnocite: |\n  " + ", ".join("@" + k for k in keys) + "\n---\n"
    args = ["-f", "markdown", "-t", "latex", "--citeproc", f"--bibliography={root / st['bibliography']}"]
    csl = root / st["csl"] if st.get("csl") else None
    if csl and csl.exists():
        args.append(f"--csl={csl}")
    r = subprocess.run(["pandoc", *args], input=stub, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit("pandoc (bibliography) failed:\n" + r.stderr)
    return "\\chapter*{Bibliography}\n\\addcontentsline{toc}{chapter}{Bibliography}\n\\markboth{Bibliography}{Bibliography}\n" + r.stdout


def title_page(root: Path, st: dict) -> str:
    name = st["name"] or root.name
    vol = {}
    try:
        import yaml  # noqa: F401
        y = yaml.safe_load((root / "chapters" / "_toc.yaml").read_text(encoding="utf-8")) or {}
        vol = y.get("volume") or {}
    except Exception:                                      # noqa: BLE001
        pass
    sub = vol.get("subtitle") or ""
    eds = [str(x) for x in (vol.get("editors") or [])]
    people = []
    if st["left-editor"]:
        people.append(f"{st['left-name']} text edited by {st['left-editor']}")
    if st["right-editor"]:
        people.append(f"Translated by {st['right-editor']}")
    if not people and eds:
        people.append("Edited by " + ", ".join(eds))
    lines = ["\\begin{titlepage}\\centering\\vspace*{30mm}", f"{{\\LARGE {tex_esc(name)}\\par}}"]
    if sub:
        lines.append(f"\\vspace{{6mm}}{{\\large {tex_esc(sub)}\\par}}")
    for p in people:
        lines.append(f"\\vspace{{10mm}}{{\\normalsize {tex_esc(p)}\\par}}")
    lines.append("\\end{titlepage}")
    return "\n".join(lines)


SECTIONSPACE = {"none": "", "small": "0.5\\baselineskip", "line": "\\baselineskip"}
TITLES = {"bold": "\\bfseries", "italic": "\\itshape", "bolditalic": "\\bfseries\\itshape", "plain": ""}
# the page's own type at its head and foot, whichever side's font and size are on when the page is set
HF = "{\\normalfont\\facingmain\\normalsize "
HEADERS = {
    "top": "\\def\\@evenhead{" + HF + "\\thepage\\hfil\\slshape\\leftmark}}\\def\\@oddhead{" + HF + "{\\slshape\\rightmark}\\hfil\\thepage}}\\let\\@evenfoot\\@empty\\let\\@oddfoot\\@empty",
    "split": "\\def\\@evenhead{" + HF + "\\hfil\\itshape\\leftmark\\hfil}}\\def\\@oddhead{" + HF + "\\hfil\\itshape\\rightmark\\hfil}}\\def\\@evenfoot{" + HF + "\\hfil\\thepage\\hfil}}\\let\\@oddfoot\\@evenfoot",
    "foot": "\\let\\@evenhead\\@empty\\let\\@oddhead\\@empty\\def\\@evenfoot{" + HF + "\\hfil\\thepage\\hfil}}\\let\\@oddfoot\\@evenfoot",
    "none": "\\let\\@evenhead\\@empty\\let\\@oddhead\\@empty\\let\\@evenfoot\\@empty\\let\\@oddfoot\\@empty\\let\\ps@plain\\ps@empty",
}


def section_gap(v: str) -> str:
    """facing-sectionspace as a TeX length: a name, a number of lines (0.75) or a measure (4mm). "" for none."""
    v = str(v or "").strip().lower()
    if v in SECTIONSPACE:
        return SECTIONSPACE[v]
    if not FM.sectionspace_ok(v):
        return SECTIONSPACE["small"]
    if re.search(r"[a-z]", v):
        return v.replace(" ", "")
    return f"{float(v):g}\\baselineskip" if float(v) else ""


LINECOUNT = {"page": "page", "section": "pstart", "through": "section"}      # reledmac's names; its "section" is our part


# Where facing pages break. reledpar gives each page the smaller line count of its two sides from the run before, by the page's
# place in the book; once pages differ in length (\facingkeep) a change moves down one page a run, and a long book needs dozens.
# Here the right page takes its count from the left one just set, and a left page is cut only when its right page, opening at
# the same line, was full sooner; that is kept in the .aux file. Footnotes on the right side make many such cuts, again one page
# a run, so a part that has them keeps reledpar's own way (part_tex), and there a title can still end a page.
PAGE_BREAKS = r"""
\makeatletter
\newcommand{\facinglimit}[2]{\expandafter\gdef\csname facing@lim@#1\endcsname{#2}}
\newcommand{\facing@at}{\the\l@dpscL.\the\@donetotallinesL}
\renewcommand*{\Leftpagehook}{\iffacing@keep\facing@leftpage\fi}
\newcommand{\facing@leftpage}{\xdef\facing@key{\the\pstarts@facing.\facing@at}%
  \ifcsname facing@lim@\facing@key\endcsname\global\l@dminpagelines=\csname facing@lim@\facing@key\endcsname\relax
  \else\global\l@dminpagelines=1000\relax\fi}
\newcount\pstarts@facing                         % which part of the book: chunks are counted from 1 in each
\newcommand{\facingtitles}[1]{\global\advance\pstarts@facing by 1\relax\ifnum#1=1 \global\facing@keeptrue\else\global\facing@keepfalse\fi}
\let\facing@writeL\@writelinesonpageL
\renewcommand*{\@writelinesonpageL}[1]{\xdef\facing@left{\the\numpagelinesL}\facing@writeL{#1}}
\renewcommand*{\Rightpagehook}{\iffacing@keep\global\l@dminpagelines=\facing@left\relax\fi}
\let\facing@writeR\@writelinesonpageR
\renewcommand*{\@writelinesonpageR}[1]{%
  \iffacing@keep\ifnum\numpagelinesR<\facing@left\relax\facing@save
  \else\ifcsname facing@lim@\facing@key\endcsname\facing@save\fi\fi\fi\facing@writeR{#1}}
\newcommand{\facing@save}{\immediate\write\@auxout{\string\facinglimit{\facing@key}{\the\numpagelinesR}}}
\makeatother
"""


def settings_tex(root: Path, st: dict) -> str:
    """What project.yaml adds after the preamble: page and type, where line numbers start again, another edition's numbers.
    The macros are here, not in the preamble, since each project keeps its own copy of that."""
    p = POLY.get(st["left"])
    s = PS.for_output(PS.read(root), "pdf")
    s.pop("engine", None)
    lc = LINECOUNT.get(st["linecount"], "page")
    n = int(st["lineevery"]) if re.fullmatch(r"[1-9]\d?", str(st["lineevery"])) else 5
    every = "".join(f"\\setcounter{{{c}{r}}}{{{n}}}" for r in ("", "R") for c in ("firstlinenum", "linenumincrement")) + "\n"
    return ("% from project.yaml (facing_pdf.py)\n" + (PS.facing_tex(s, p[0] if p else "") if s else "") +
            f"\\lineation{{{lc}}}\\lineationR{{{lc}}}\n" + every +
            f"\\newcommand{{\\facingtitle}}{{{TITLES.get(st['titles'], TITLES['bold'])}}}\n"
            + f"\\makeatletter\\def\\ps@facingpage{{{HEADERS.get(st['headers'], HEADERS['top'])}\\let\\@mkboth\\markboth}}\\AtBeginDocument{{\\pagestyle{{facingpage}}}}\\makeatother\n" +
            # between two sections: with less than three and a half lines left, the next one starts on the next page. reledpar runs
            # \\facingkeep when both sides are level again and then compares \\pagetotal with its goal
            "\\makeatletter\\newif\\iffacing@keep\\newcommand{\\facingkeep}{\\iffacing@keep\\check@goal\\ifdim\\dimexpr\\ledthegoal-\\pagetotal<3.5\\baselineskip\\global\\pagetotal=\\ledthegoal\\fi\\fi}\\makeatother\n"
            "\\newcommand{\\facingkeepcolumns}{\\par\\ifdim\\dimexpr\\pagegoal-\\pagetotal<3.5\\baselineskip\\break\\fi}\n"
            # the translation's font (an original's font may have no Latin letters), and the Greek raised dot: the usual character
            # for it, or the other one where a font has only that
            "\\makeatletter\\AtBeginDocument{\\edef\\facing@main{\\rmdefault}}\\protected\\def\\facingmain{\\fontfamily{\\facing@main}\\selectfont}\\makeatother\n"
            "\\protected\\def\\facinganoteleia{\\iffontchar\\font\"B7 \\char\"B7 \\else\\iffontchar\\font\"387 \\char\"387 \\else\\char\"B7 \\fi\\fi}\n"
            "\\newcommand{\\facingedbar}{\\textup{\\textbar}}\n"
            "\\newcommand{\\facingedpageleft}[1]{\\facingedbar\\ledleftnote{\\facingmain\\footnotesize\\itshape #1}}\n"
            "\\newcommand{\\facingedpageright}[1]{\\facingedbar\\ledrightnote{\\facingmain\\footnotesize\\itshape #1}}\n"
            "\\newcommand{\\facingedlineleft}[1]{\\ledleftnote{\\facingmain\\footnotesize\\itshape #1}}\n"
            "\\newcommand{\\facingedlineright}[1]{\\ledrightnote{\\facingmain\\footnotesize\\itshape #1}}\n"
            "\\newcommand{\\facingedinline}[1]{{\\facingmain\\footnotesize[#1]}}\n"
            "\\setsidenotesep{\\enspace}\n" + (PAGE_BREAKS.lstrip() if st["pages"] == "facing" else "")
            # reledpar measures its columns when it is loaded, before the margins above are known; the gap holds the line numbers
            + ("\\AtBeginDocument{\\setlength{\\Lcolwidth}{0.445\\textwidth}\\setlength{\\Rcolwidth}{0.445\\textwidth}"
               "\\setlength{\\emergencystretch}{3em}\\setlength{\\linenumsep}{.5pc}}\n"
               if st["pages"] == "columns" else ""))


def half_title(root: Path, st: dict, entry: FM.Entry, first: str, last: str) -> str:
    """The first page of an export of one part (so that its first left page is a left page)."""
    what = "" if not (first or last) else f"\\vspace{{4mm}}{{\\normalsize Sections {tex_esc(first or 'the first')} to {tex_esc(last or 'the last')}\\par}}"
    if first and first == last:
        what = f"\\vspace{{4mm}}{{\\normalsize Section {tex_esc(first)}\\par}}"
    return ("\\thispagestyle{empty}\\begin{center}\\vspace*{30mm}{\\LARGE " + tex_esc(st["name"] or root.name) + "\\par}"
            + (f"\\vspace{{6mm}}{{\\large {tex_esc(FM.part_title(root, entry))}\\par}}") + what + "\\end{center}\\clearpage")


def pick_part(root: Path, st: dict, entries: list, part: str) -> FM.Entry:
    want = Path(part).name
    e = next((x for x in entries if x.kind == "facing" and x.stem == want), None)
    if not e:
        raise SystemExit(f"No such part: {part}")
    return e


def build_tex(root: Path, part: str = "", first: str = "", last: str = "", csl: str = "") -> str:
    st = FM.settings(root)
    if csl:
        st["csl"] = csl
    entries = FM.read_contents(root)
    whole = not part
    if part:
        one = pick_part(root, st, entries, part)
        entries = [one] + [e for e in entries if e.kind == "generate" and e.target == "bibliography"]
    build = root / "build" / "facing"
    build.mkdir(parents=True, exist_ok=True)
    order = {}
    for e in entries:
        if e.kind == "facing":
            for r in FM.pair(root, e.target)[2]:
                order.setdefault(r.id, len(order) + 1)
    ids_file = build / "ids.json"
    ids_file.write_text(json.dumps(order), encoding="utf-8")
    files = []
    for e in entries:
        if e.kind == "chapter":
            files.append(root / e.target)
        elif e.kind == "facing" and whole or e.kind == "facing" and not (first or last):
            files += list(FM.part_files(root, e.target, st))
        elif e.kind == "facing":                             # only what the exported sections cite
            keep = {r.id for r in FM.row_range(FM.pair(root, e.target)[2], first, last)}
            for f in FM.part_files(root, e.target, st):
                if f.exists():
                    x = build / f"_cited-{f.name}"
                    x.write_text(FM.only_blocks(FM.read_side(f), keep), encoding="utf-8")
                    files.append(x)
    pre = style_file(root, "facing-preamble.tex").read_text(encoding="utf-8")
    langs = []
    for code in (st["left"], st["right"]):
        p = POLY.get(code)
        if p and p[0] != "english" and p[0] not in [x[0] for x in langs]:
            langs.append(p)
    pre += "".join(f"\\setotherlanguage[{o}]{{{n}}}\n" if o else f"\\setotherlanguage{{{n}}}\n" for n, o in langs)
    pre += settings_tex(root, st)
    size = PS.points(PS.for_output(PS.read(root), "pdf").get("size"))
    if size:                                                # the class option too, so \small, \large ... follow
        near = min((10, 11, 12), key=lambda x: abs(x - size))
        pre = re.sub(r"(\\documentclass\[[^\]]*?)\d+pt", lambda m: f"{m.group(1)}{near}pt", pre, count=1)
    body = [pre, "\\begin{document}"]
    body += (["\\frontmatter", title_page(root, st), "\\tableofcontents", "\\mainmatter"] if whole else
             ["\\mainmatter", half_title(root, st, entries[0], first, last)])
    for e in entries:
        if e.kind == "facing":
            body.append(part_tex(root, st, e, first, last, alone=not whole))
        elif e.kind == "chapter":
            body.append(chapter_tex(root, st, e, ids_file))
        elif e.target == "bibliography":
            body.append(bibliography_tex(root, st, files))
        elif e.target == "index-locorum":
            body.append("\\cleardoublepage\\printindex[loc]")
    body.append("\\end{document}")
    return "\n\n".join(body) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--tex-only", action="store_true")
    ap.add_argument("--part", default="", help="one part (text/01-name) instead of the book")
    ap.add_argument("--from", dest="first", default="", help="with --part: the first section")
    ap.add_argument("--to", dest="last", default="", help="with --part: the last section")
    ap.add_argument("--csl", default="", help="another citation style, for this export only")
    a = ap.parse_args()
    import os
    root = Path(a.root or os.environ.get("VOLUME_ROOT") or ".").resolve()
    if not FM.is_facing(root):
        print("This project is not a facing translation (project.yaml: type: facing).")
        return 2
    st = FM.settings(root)
    if (a.first or a.last) and not a.part:
        print("--from and --to need --part.")
        return 2
    try:
        tex = build_tex(root, a.part, a.first, a.last, a.csl)
    except ValueError as ex:
        print(ex)
        return 2
    build = root / "build" / "facing"
    job = "part" if a.part else "book"
    tf = build / f"{job}.tex"
    tf.write_text(tex, encoding="utf-8")
    print(f"wrote {tf.relative_to(root)}")
    if a.tex_only:
        if a.out:
            out = root / a.out
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tf, out)
            print(f"wrote {a.out}")
        return 0
    if not shutil.which("latexmk"):
        print("latexmk is not installed (it comes with MacTeX or TeX Live); the .tex file is ready in build/facing/.")
        return 1
    r = subprocess.run(["latexmk", "-xelatex", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                        "-e", "$max_repeat=12",          # page breaks may need more than its usual 5 runs when notes have moved
                        f"{job}.tex"], cwd=build, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        log = (build / f"{job}.log").read_text(encoding="utf-8", errors="replace") if (build / f"{job}.log").exists() else r.stdout
        errs = [ln for ln in log.split("\n") if ln.startswith("!") or ":" in ln and "error" in ln.lower()]
        print("LaTeX stopped:\n" + "\n".join(errs[:20] or log.split("\n")[-30:]))
        return 1
    short = re.sub(r"[^\w.-]+", "-", st["short-name"] or st["name"] or root.name).strip("-")[:40] or "book"
    out = Path(a.out) if a.out else root / "build" / "pdf" / f"{short}.pdf"
    out = out if out.is_absolute() else root / out
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(build / f"{job}.pdf", out)             # dated now, also when LaTeX had nothing to do again
    log = (build / f"{job}.log").read_text(encoding="utf-8", errors="replace") if (build / f"{job}.log").exists() else ""
    lost = re.findall(r"Missing character: There is no (\S+)", log)
    if lost:                                                # LaTeX leaves these out without an error
        print(f"NOTE: {len(lost)} characters are missing from the PDF, because the font does not have them ({' '.join(sorted(set(lost))[:12])}). Choose another font.")
    for m in re.findall(r"page_setup: (the font .+? is not installed)", log.replace("\n", " "))[:2]:
        print(f"NOTE: {m}; the house font is used.")
    print(f"wrote {out.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
