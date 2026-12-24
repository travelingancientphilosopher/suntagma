#!/usr/bin/env python3
"""
Concatenate all chapters (in _toc.yaml order; part and chapter number come from there) into one markdown file for
a full-volume build.

Each chapter file carries its own YAML frontmatter (title, authors,
part, ...); pandoc can't merge several such blocks sensibly in a
multi-file build, so this script reads each chapter's frontmatter itself,
turns it into a visible part/chapter heading + byline, and concatenates
the bodies under a single volume-level metadata block.

    python3 scripts/export/assemble_volume.py --out build/_volume.md

Chapters whose frontmatter says status: stub are skipped by default (pass
--include-stubs to include them, e.g. to sanity-check the full TOC
flows correctly even before every chapter has real content).
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import sys
from pathlib import Path

import yaml

import toc as tocmod
import extract_comments as ec
import page_setup

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS, BIB
TOC = CHAPTERS / "_toc.yaml"

FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def split_frontmatter(text: str):
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    meta = yaml.safe_load(m.group(1)) or {}
    body = text[m.end():]
    return meta, body


_BIB_NAMES = (r"bibliography|references|works cited|literature cited|bibliography and works cited|"
              r"primary sources|secondary sources|select bibliography|literature|sources|abbreviations and editions")
_BIB_HEAD = re.compile(r"^(#{1,6})\s*(?:" + _BIB_NAMES + r")\s*:?\s*(?:\{[^}]*\})?\s*$", re.I)


def strip_bibliography(body: str) -> tuple[str, int]:
    """Take a chapter's own bibliography out of its body: the heading, a typed list under it and any
    refs divs (`::: {#refs...}`) -- but keep footnote definitions and comment blocks, which some chapters
    keep AFTER the list. Returns (body, number of blocks removed)."""
    out, level, removed = [], None, 0
    for b in ec.parse_blocks(body):
        first = b.text.lstrip().split("\n", 1)[0] if b.kind == "para" else ""
        hm = re.match(r"^(#{1,6})\s", first)
        if b.kind in ("def", "html") or b.kind == "front":
            out.append(b)
            continue
        if _BIB_HEAD.match(first) and "\n" not in b.text.strip():
            level = len(hm.group(1)) if hm else 1
            removed += 1
            continue
        if level is not None:
            if hm and len(hm.group(1)) <= level:
                level = None                    # the next section of the chapter
            else:
                removed += 1
                continue
        out.append(b)
    return ec.join_blocks(out), removed


def nocite_keys(meta) -> list[str]:
    raw = meta.get("nocite")
    if not raw:
        return []
    return re.findall(r"@([^\s,;\]]+)", " ".join(raw) if isinstance(raw, list) else str(raw))


def _fn_order(text: str) -> list[str]:
    """Footnote keys in the order pandoc numbers them (first reference), as style/filters/fnref.lua reads them."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    keys, seen = [], set()
    for m in re.finditer(r"\[\^([^\]\s]+)\]", text):
        is_def = (m.start() == 0 or text[m.start() - 1] == "\n") and text[m.end():m.end() + 1] == ":"
        if not is_def and m.group(1) not in seen:
            seen.add(m.group(1))
            keys.append(m.group(1))
    return keys


def prepare_notes(body: str, ns: str, renumber: bool) -> str:
    """Make a chapter's footnote labels unique in the assembled volume (every chapter has its own [^1], [^2] ...;
    pandoc silently keeps only the FIRST definition of a duplicated label). With `renumber` (footnote numbers restart
    in each chapter) the fnref.lua links `[n](#fn-key)` are turned into the chapter-local number here, since
    fnref.lua would count over the whole volume."""
    if renumber:
        order = {k: i + 1 for i, k in enumerate(_fn_order(body))}
        body = re.sub(r"\[([^\]]*)\]\(#fn-([^)\s]+)\)", lambda m: str(order.get(m.group(2), m.group(1))), body)
        body = re.sub(r"\[([^\]]*)\]\{#fn-([^}\s]+)\}", lambda m: str(order.get(m.group(2), m.group(1))), body)
    body = re.sub(r"\[\^([^\]\s]+)\]", lambda m: f"[^{ns}-{m.group(1)}]", body)
    return re.sub(r"\(#fn-([^)\s]+)\)", lambda m: f"(#fn-{ns}-{m.group(1)})", body)


_HL = re.compile(r"(?<![=+:|\-])==(?=[^\s=+:|])([^\n=]+?)(?<=\S)==(?![=+:|\-])")


def unnumber_headings(body: str) -> str:
    """`numbered-headings: false` in a chapter: each of its headings gets {.unnumbered} (in its own {...} if it has one)."""
    def one(m: re.Match) -> str:
        head, attrs = m.group(1), m.group(2)
        if attrs is None:
            return head + " {.unnumbered}"
        return head + (" " + attrs if re.search(r"(?:^|\s)(?:\.unnumbered|-)(?:\s|$)", attrs[1:-1]) else " {" + attrs[1:-1].strip() + " .unnumbered}")
    return re.sub(r"(?m)^(#{1,6}[ \t]+.*?)[ \t]*(\{(?:[#.-]|[\w-]+=)[^{}\n]*\})?[ \t]*$", one, body)


def strip_highlights(body: str) -> tuple[str, int]:
    """PDF: no ==highlight== marks (they are for the Word files). The highlighted text itself stays (it is
    usually a citation still to be checked), except a highlighted bracketed note to the editors, which goes."""
    n = 0

    def one(m):
        nonlocal n
        n += 1
        return "" if m.group(1).lstrip().startswith("\\[") else m.group(1)

    lines = [ln if ln.lstrip().startswith(("+", "|")) else _HL.sub(one, ln) for ln in body.split("\n")]
    return "\n".join(lines), n


IND = "`\\hspace*{0.63cm}`{=latex}"    # the affiliation line is indented, the names are not (chapterbyline)


def byline(meta) -> str:
    """Author names plus affiliation(s). One shared affiliation -> one italic line under the
    names; differing affiliations -> a "Name, *Affiliation*" line per author."""
    people = [(a["name"], a.get("affiliation")) for a in tocmod.authors(meta)]
    affs = [aff for _, aff in people if aff]
    if not affs:
        return ", ".join(n for n, _ in people)
    if len(set(affs)) == 1 and len(affs) == len(people):
        return ", ".join(n for n, _ in people) + f"  \n{IND}*{affs[0]}*"
    return "\n\n".join(f"{n}  \n{IND}*{aff}*" if aff else n for n, aff in people)   # a block per author (gap: chapterbyline's \\parskip)


_STOP = {"a", "an", "the", "of", "in", "on", "at", "to", "for", "from", "and", "or", "with", "by", "as", "between"}


def _last_name(full: str) -> str:
    words = full.split()
    if not words:
        return ""
    i = len(words) - 1
    while i > 0 and words[i - 1][:1].islower() and not words[i - 1].endswith("."):
        i -= 1                                        # van der, von, de ...
    return " ".join(words[i:])


def _plain(s: str) -> str:
    s = re.sub(r"\^[^^]*\^|~[^~]*~", "", str(s))        # superscripts, subscripts
    return re.sub(r"[*_`\\\[\]{}]", "", s).strip()


def running_head(meta, how: str = "") -> str:
    """Same rule as chapter-header.lua: "Hale: Philosophical Strangers". `how`: project.yaml `page: running-head:`,
    "title" or "author" for that part alone."""
    author = _plain(meta.get("running-author") or "")
    if not author:
        names = [_last_name(_plain(a["name"])) for a in tocmod.authors(meta)]
        author = (names[0] if len(names) == 1 else f"{names[0]} and {names[1]}" if len(names) == 2
                  else f"{names[0]} et al." if names else "")
    if how == "author" and author:
        return author
    if how == "title":
        author = ""
    title = _plain(meta.get("short-title") or meta.get("running-title") or "")
    if not title:
        out, cut = [], False
        budget, used = 75 - len(author) - 2, 0       # whole head ("Author: Title") stays on one line
        for w in _plain(meta.get("title", "")).split():
            add = len(w) + (1 if out else 0)
            if out and used + add > budget:
                cut = True
                break
            used += add
            out.append(w.rstrip(":"))
            if w[-1:] in ":?!":
                break
        while len(out) > 1 and re.sub(r"[^\w]", "", out[-1].lower()) in _STOP:
            out.pop()
            cut = True
        title = " ".join(out).rstrip(",;") + ("…" if cut else "")
    return f"{author}: {title}" if author and title else author or title


def tex_escape(s: str) -> str:
    return "".join({"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
                    "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}.get(c, c) for c in s)


def plain_title(text) -> str:
    """A title as plain text for a PDF bookmark: no line-break marker, no markdown emphasis."""
    t = " ".join(str(text).replace("//", " ").split())
    return re.sub(r"[*_`\\]|\{\.[^}]*\}", "", t)


def head_latex(text: str, label: str | None = None, bookmark: tuple[int, str] | None = None) -> str:
    """Running head from here on; the chapter's first page has none (plain page style). `label`: a LaTeX
    label set on that first page, for the page numbers in the Contents (see contents_md)."""
    lab = "\\label{" + label + "}\\chapanchor{tgt:" + label + "}" if label else ""
    if bookmark:    # (level, text): an own bookmark (pandoc's, for an unnumbered heading, points at the wrong page)
        level, btext = bookmark
        name = re.sub(r"[^A-Za-z0-9]", "", label or btext)
        lab += ("\\bmchapter" if level == 2 else "\\bmmatter") + "\\pdfbookmark[" + str(level) + "]{" + tex_escape(plain_title(btext)) + "}{bm" + name + "}"
    # \stepcounter/\setcounter: sections restart at 1 in every chapter (see \volumenumbering in style/preamble.tex)
    return ("```{=latex}\n\\renewcommand{\\chaprunhead}{" + tex_escape(text) + "}\\thispagestyle{plain}"
            + "\\stepcounter{chapsec}\\setcounter{subsection}{0}" + lab + "\n```\n")


def formal_title(meta) -> str:
    """The chapter's formal title for the Contents: `title: subtitle` as one line (markdown), the " // " line
    breaks of the title block turned into spaces. A space instead of the colon after ? ! : or before a
    subtitle that starts in lower case ("... Critique" + "in Eighteenth-Century ...")."""
    def one(v):
        return " ".join(str(v or "").replace("//", " ").split())
    title, sub = one(meta.get("title")), one(meta.get("subtitle"))
    if not sub:
        return title
    sep = " " if title[-1:] in "?!:" or sub[:1].islower() else ": "
    return title + sep + sub


def title_parts(meta) -> tuple[str, str]:
    """(title, subtitle) of a chapter for the Contents, each on its own line there; " // " breaks -> spaces."""
    def one(v):
        return " ".join(str(v or "").replace("//", " ").split())
    return one(meta.get("title")), one(meta.get("subtitle"))


def author_line(meta) -> str:
    names = [a["name"] for a in tocmod.authors(meta)]
    return names[0] if len(names) == 1 else " and ".join(names) if len(names) == 2 else ", ".join(names[:-1]) + ", and " + names[-1] if names else ""


def contents_md(rows) -> list[str]:
    """The Contents page of the PDF (--contents). Each chapter: a line with its number, SHORT title (`short-title:` in
    _toc.yaml) and page; under it the FORMAL title and the authors. Page numbers are \\pageref to the labels set by
    head_latex (a second LaTeX run, which pandoc does by itself). A chapter whose status is `stub` is not built (unless --include-stubs) but is still listed, with "TBC" in place of the page. The tocXXX divs are LaTeX environments
    (style/filters/centered.lua, style/preamble.tex)."""
    out = [head_latex("Contents", None, (1, "Contents")), "# Contents {.unnumbered}", ""]
    last_part = None
    for r in rows:
        if r["part"] and r["part"] != last_part:
            out += ["::: tocpart", re.sub(r"^([IVXLCivxlc]+|\d+|[A-Za-z])\.", r"\1\\.", r["part"].upper()), ":::", ""]   # "II." would start a list
            last_part = r["part"]
        numbered = r["number"] is not None
        num = f"`\\tocnum{{{r['number']}}}`{{=latex}}" if numbered else ""
        # the titles are links to the chapter's first page (the named destination head_latex's \pdfbookmark sets); a chapter that
        # is only listed (TBC, no page built) has nothing to link to
        dest = None if r.get("tbc") else "tgt:" + r["ref"]

        def link(txt):
            return f"`\\hyperlink{{{dest}}}{{`{{=latex}}{txt}`}}`{{=latex}}" if dest and txt else txt
        out += [f"::: {'tocshort' if numbered else 'tocshortu'}",
                f"{num}{link(r['label'])}" + ("`\\toctbc`{=latex}" if r.get("tbc") else f"`\\tocpage{{{r['ref']}}}`{{=latex}}"), ":::", ""]
        lines = [x for x in (link(r.get("formal") or ""), link(f"*{r['sub']}*") if r.get("sub") else "", f"*{r['authors']}*" if r.get("authors") else "") if x]
        if lines:
            out += [f"::: {'tocformal' if numbered else 'tocformalu'}", "\n\n".join(lines), ":::", ""]
    out += ["\\newpage", ""]
    return out


def _us_date(d) -> str:
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def stamp_line(entries) -> str:
    """The line under the PDF's title block: `Review copy generated November 30, 2026; text last revised November 29, 2026`
    (printed small and italic by style/filters/chapter-header.lua). "Last revised" is the newest modification time of the chapter files; it is left out when it is today."""
    import datetime
    today = datetime.date.today()
    times = [e.path.stat().st_mtime for e in entries if e.path.exists()]
    text = f"Review copy generated {_us_date(today)}"
    if times:
        rev = datetime.date.fromtimestamp(max(times))
        if rev != today:
            text += f"; text last revised {_us_date(rev)}"
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--include-stubs", action="store_true")
    ap.add_argument("--restart-sections", action="store_true",
                    help="PDF: chapter and part headings unnumbered (the chapter's own number is in its title), and the "
                    "chapter's sections numbered 1, 2, 3 ... again in every chapter (instead of 4.1, 4.2 ... after the "
                    "volume-wide heading count)")
    ap.add_argument("--stub-pages", action="store_true",
                    help="a chapter with status: stub gets a one-page placeholder (title, authors, 'TBC' note, abstract) "
                    "instead of being left out; its Contents entry is marked (TBC) and has a page number")
    ap.add_argument("--stamp", action="store_true",
                    help="a small italic line under the title block: when this copy was generated and when the text "
                    "was last revised (the newest chapter file)")
    ap.add_argument("--contents", action="store_true",
                    help="put a Contents page (short title, formal title, authors, page) after the title block; "
                    "for the PDF only (the page numbers are LaTeX)")
    ap.add_argument("--combined-bibliography", action="store_true",
                    help="take every chapter's own bibliography out and end the volume with ONE bibliography "
                    "of everything cited in it (plus each chapter's `nocite` entries); footnote numbering restarts "
                    "in every chapter")
    args = ap.parse_args()

    volume, entries = tocmod.load()
    head_how = page_setup.for_output(page_setup.read(ROOT), "pdf").get("running-head", "")

    parts_seen = set()
    out = [
        "---",
        f"title: \"{volume['title']}\"",
        "assembled-volume: true",               # for style/filters/contents.lua
        "author:",
    ]
    for ed in volume["editors"]:
        out.append(f'  - "{ed}"')
    if volume.get("subtitle"):
        out.append(f'subtitle: "{volume["subtitle"]}"')
    if args.stamp:
        out.append("stamp: '" + stamp_line(entries).replace("'", "''") + "'")
    out.append(f"bibliography: {BIB.relative_to(ROOT).as_posix()}")
    nocite_at = len(out)
    out += ["---", ""]
    if args.restart_sections:
        out += ["```{=latex}", "\\volumenumbering", "```", ""]
    toc_at = len(out)
    rows: list[dict] = []
    nocite: list[str] = []

    included, skipped, placeholders = 0, 0, 0
    for entry in entries:
        path = entry.path
        if not path.exists():
            skipped += 1
            continue
        meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
        placeholder = meta.get("status") == "stub" and not args.include_stubs and args.stub_pages
        if meta.get("status") == "stub" and not args.include_stubs and not placeholder:
            skipped += 1
            if args.contents:       # not built, but listed in the Contents, marked TBC instead of a page number
                rows.append({"number": entry.number, "part": entry.part, "ref": None, "tbc": True,
                             "label": entry.short_title or str(meta.get("title", entry.id)),
                             "formal": "" if not entry.short_title or title_parts(meta)[0].lower() == entry.short_title.lower() else title_parts(meta)[0], "sub": title_parts(meta)[1],
                             "authors": author_line(meta)})
            continue

        part = entry.part
        if part and part not in parts_seen:
            if args.restart_sections:    # a page of its own: "Part II" / "Cross-Cultural Transmissions"
                m = re.match(r"^\s*([IVXLCivxlc]+|\d+)\.\s*(.*)$", part)
                plabel, ptitle = (f"Part {m.group(1)}", m.group(2)) if m else ("", part)
                out.append("```{=latex}\n\\clearpage\\pdfbookmark[1]{" + tex_escape(plain_title(part)) + "}{bmpart"
                           + str(len(parts_seen) + 1) + "}\\partpage{" + tex_escape(plabel) + "}{" + tex_escape(ptitle) + "}\n```\n")
            else:
                out.append(f"# {part}\n")
            parts_seen.add(part)
        bm_title = (f"{entry.number}. " if entry.number is not None else "") + plain_title(meta.get("title", entry.id))
        out.append(head_latex(running_head(meta, head_how), f"ch:{entry.id}", (2 if entry.number is not None and entry.part else 1, bm_title)))
        rows.append({"number": entry.number, "part": entry.part, "ref": f"ch:{entry.id}",
                     "label": (entry.short_title or str(meta.get("title", entry.id))) + (" (TBC)" if placeholder else ""),
                     "formal": "" if not entry.short_title or title_parts(meta)[0].lower() == entry.short_title.lower() else title_parts(meta)[0], "sub": title_parts(meta)[1], "authors": author_line(meta)})
        title = meta.get("title", entry.id)
        if args.restart_sections:
            title = " ".join(str(title).replace("//", " ").split())     # the " // " is a line break of the title block
        number = entry.number
        if number is not None and args.restart_sections:    # "Chapter 8:" on a line above the title
            out.append("```{=latex}\n\\chapterlabel{Chapter " + str(number) + ":}\n```\n")
            heading = f"# {title}"
        else:
            heading = f"# {number}. {title}" if number is not None else f"# {title}"
        ack = meta.get("acknowledgments") or meta.get("acknowledgements")
        ack_note = bool(ack) and bool(args.restart_sections) and not placeholder   # PDF: "*" after the title, note at the foot of this page
        if ack_note:
            heading += "^\\*^"
        if args.restart_sections:
            heading += " {.unnumbered}"
        out.append(heading)
        out.append("")
        if args.restart_sections and meta.get("subtitle"):
            out += ["::: chaptersubtitle", " ".join(str(meta["subtitle"]).replace("//", " ").split()), ":::", ""]
        out += ["::: chapterbyline", strip_highlights(byline(meta))[0], ":::", ""] if args.restart_sections else [byline(meta), ""]
        if ack_note:
            out += ["::: ackfn", " ".join(str(ack).split()), ":::", ""]
        if args.restart_sections and (placeholder or not re.match(r"\s*#", re.sub(r"<!--.*?-->", "", body, flags=re.S))):
            # no heading opens the text: leave the gap a heading would (its space above)
            out.append("```{=latex}\n\\vspace{1.3\\baselineskip}\\makeatletter\\@afterindentfalse\\@afterheading\\makeatother\n```\n")
        if placeholder:             # stands in for the chapter: a note and the abstract, none of the stub's own text
            out += ["::: center", "*This chapter is still to come (TBC).*", ":::", ""]
            abstract = " ".join(str(meta.get("abstract") or "").split())
            if abstract:
                out += ["::: abstractbox", abstract, ":::", ""]
            out += ["\\newpage", ""]
            placeholders += 1
            continue
        if args.restart_sections:
            body, n_hl = strip_highlights(body)
            if n_hl:
                print(f"note: {entry.id}: {n_hl} ==highlight== mark(s) left out of the PDF")
        if args.combined_bibliography:
            body, n_removed = strip_bibliography(body)
            for k in nocite_keys(meta):
                if k == "*":
                    print(f"warning: {entry.id}: `nocite: @*` would list the WHOLE of bib/volume.bib; ignored here")
                elif k not in nocite:
                    nocite.append(k)
            if not n_removed:
                print(f"note: {entry.id}: no bibliography section found to take out")
            out.append("```{=latex}\n\\resetfn\n```\n")
        body = prepare_notes(body, f"c{included + 1}", args.combined_bibliography)
        if str(meta.get("numbered-headings", "")).strip().lower() in ("false", "no", "off"):
            body = unnumber_headings(body)
        # Shift the chapter's own headings down one level so they nest
        # under the volume-level chapter heading above.
        shifted = re.sub(r"^(#{1,5}) ", r"#\1 ", body, flags=re.MULTILINE)
        # a chapter's own ::: {#contents} lists that chapter's headings (style/filters/contents.lua)
        shifted = re.sub(r"(?m)^(:{3,}[ \t]*\{[^}\n]*#contents(?![\w-]))",
                         lambda m: m.group(1) + ' scope="chapter"' + ("" if args.restart_sections else ' numbers="no"'), shifted)
        out.append(shifted.strip())
        out.append("")
        if ack and not ack_note:
            out.append('::: {custom-style="Acknowledgments"}')
            out.append(f"*Acknowledgments.* {' '.join(str(ack).split())}")
            out.append(":::")
            out.append("")
        out.append("\\newpage")
        out.append("")
        included += 1

    if args.combined_bibliography:
        if nocite:
            out.insert(nocite_at, "nocite: |\n  " + ", ".join("@" + k for k in nocite))
        out += [head_latex("Bibliography", "ch:bibliography", (1, "Bibliography")), "# Bibliography {.unnumbered}", "", "::: {#refs}", ":::", ""]
        rows.append({"number": None, "part": None, "ref": "ch:bibliography", "label": "Bibliography"})
    if args.contents:
        out[toc_at:toc_at] = contents_md(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(out), encoding="utf-8")
    print(f"assembled {included} chapter(s) into {args.out} ({skipped} skipped" + (f", {placeholders} placeholder page(s) for stubs" if placeholders else "") + ")")


if __name__ == "__main__":
    main()
