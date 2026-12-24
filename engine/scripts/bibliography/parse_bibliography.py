#!/usr/bin/env python3
"""
Heuristic parser for an author's own typed-out bibliography/reference list
at the end of a chapter, e.g.:

    **Bibliographical references**

    Diels, H. (1879), *Doxographi Graeci*, Berlin.

    Visser, J. (1990), "Hermann Usener", in W.W. Barnes and W.M. Carter III
    (eds), *Classical Scholarship. A biographical Encyclopedia*, New
    York-London: 462-478.

    Lorenz, M. (1999), "Review article: *Placita*", *Phronesis*, 44: 135-149.

Used by link_citations.py as a fallback source when a footnote citation has
no match in your master .bib: instead of only flagging it, this module
tries to find the matching entry in the chapter's own reference list and
draft a BibTeX record from it.

This is heuristic, not a real reference parser -- it covers the common
author-year humanities patterns (book / article / edited-volume chapter)
seen in this volume's chapters so far. It will misparse anything unusual
(multi-volume works, non-Latin names, entries that don't follow "Surname,
Initials (Year), ...", etc.). Every entry it produces is tagged with a
`annote` field ("AUTO-GENERATED from typed bibliography -- verify") and
anything it can't confidently classify is emitted as an @misc with the
untouched tail text preserved in `note`, so nothing is silently dropped
or silently wrong -- it's a draft, always meant to be checked before the
volume relies on it.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re

HEADING_RE = re.compile(
    r"(?im)^#{0,6}\s*\*{0,2}(?:bibliographical references|bibliography|works cited|references)"
    r"\*{0,2}\s*(?:\{[^}]*\})?\s*$"
)

# A heading-looking line that ends the bibliography section: a markdown
# ATX heading, or another bold "section title" line.
NEXT_HEADING_RE = re.compile(r"(?m)^(?:#{1,6}\s|\*\*[A-Z][^\n*]*\*\*\s*$)")

# The chapter's footnote-definitions block (`[^N]: ...`) also ends the
# bibliography section, and often has no heading of its own in between --
# ingested chapters commonly run straight from the typed bibliography
# into the footnote block. Without this, extract_bibliography_entries()
# below would swallow every footnote definition as if it were another
# bibliography paragraph.
FOOTNOTE_BLOCK_RE = re.compile(r"(?m)^\[\^[^\]]+\]:")

# A chapter may wrap its bibliography list in a pandoc fenced div for
# styling, e.g. `::: {custom-style="Bibliography"}` ... `:::`. Those
# fence lines land as their own "paragraph" once split on blank lines --
# filter them out rather than reporting them as unparseable entries.
FENCE_RE = re.compile(r"^:{3,}\s*(?:\{[^}]*\})?\s*$")

ENTRY_RE = re.compile(
    r"""^(?P<authors>.+?)\s*
        \((?P<year>\d{4}[a-z]?)\)
        ,?\s*
        (?P<eds>eds?\.?,?\s*)?
        (?P<rest>.*)$""",
    re.VERBOSE | re.DOTALL,
)


def extract_bibliography_entries(text: str) -> list[str]:
    """Return the raw paragraph-entries of the typed bibliography, found
    after a heading like '**Bibliographical references**'. Splits on
    blank lines; stops at the next heading or end of document. Returns
    [] if no such section is found."""
    m = HEADING_RE.search(text)
    if not m:
        return []
    rest = text[m.end():]
    stops = [s.start() for s in (NEXT_HEADING_RE.search(rest), FOOTNOTE_BLOCK_RE.search(rest)) if s]
    if stops:
        rest = rest[: min(stops)]
    paras = [p.strip() for p in re.split(r"\n\s*\n", rest) if p.strip()]
    return [p for p in paras if not FENCE_RE.match(p)]


def strip_bibliography_section(text: str) -> str:
    """Remove the chapter's typed bibliography ENTRIES (any fenced-div
    wrapper and every reference) while keeping the section HEADING itself
    in place -- meant for once the entries have all been linked into
    bib/volume.bib and citeproc renders the real bibliography from that
    instead. Keeping the typed entries around at that point would just
    produce a duplicate bibliography in the built docx, but the heading
    stays so the chapter still has a titled bibliography section for
    citeproc's own rendered list to sit under. Uses the same
    heading/boundary rules as extract_bibliography_entries() above.
    Returns text unchanged if no such section is found."""
    m = HEADING_RE.search(text)
    if not m:
        return text
    before = text[: m.end()]
    rest = text[m.end():]
    stops = [s.start() for s in (NEXT_HEADING_RE.search(rest), FOOTNOTE_BLOCK_RE.search(rest)) if s]
    after = rest[min(stops):] if stops else ""
    return before.rstrip() + "\n\n" + after.lstrip("\n")


def split_authors(author_blob: str) -> list[tuple[str, str]]:
    """'Diels, H.-Kranz, W.' / 'Brenner, W., Gallo Moretti, L. and
    Orsini, L.' -> [(surname, initials), ...]. Heuristic: does not
    handle every possible name format (e.g. compound surnames with
    embedded commas)."""
    blob = re.sub(r"\s+and\s+", ", ", author_blob)
    tokens = [t.strip() for t in re.split(r",\s*", blob) if t.strip()]
    pairs = []
    i = 0
    while i < len(tokens) - 1:
        surname = tokens[i]
        initials = tokens[i + 1]
        # "H.-Kranz" -- a hyphen-joined second surname hiding in what
        # looks like the initials field.
        hy = re.match(r"^([A-Z]\.(?:[A-Z]\.)?)-(?![A-Z]\.?$)(\S.+)$", initials)   # not "J.-P." (hyphenated initials)
        if hy:
            pairs.append((surname, hy.group(1)))
            tokens[i + 1] = hy.group(2)
            i += 1
            continue
        pairs.append((surname, initials))
        i += 2
    return pairs


def bibtex_author_field(pairs: list[tuple[str, str]]) -> str:
    return " and ".join(f"{s}, {i}" for s, i in pairs)


def make_citekey(pairs: list[tuple[str, str]], year: str) -> str:
    """Surname-based citekey, using more than just the first author when
    there's more than one -- "espagne2011" vs "espagnerabaultfeuerhahn2011"
    rather than both collapsing to "espagne2011", which is what let a
    solo-authored piece and a co-authored one by the same first author
    silently collide before. Two authors: both surnames. Three or more:
    first surname + "etal", the conventional citekey shorthand."""
    if not pairs:
        return f"unknown{year}"
    surnames = [re.sub(r"[^A-Za-z]", "", s).lower() for s, _ in pairs]
    if len(surnames) == 1:
        base = surnames[0]
    elif len(surnames) == 2:
        base = surnames[0] + surnames[1]
    else:
        base = surnames[0] + "etal"
    return f"{base}{year}"


# ---------------------------------------------------------------------------
# Humanities note-style entries (initials first, year at the END):
#   T. Ferrante, *Title*, in *Journal* 18 (1992), 121-126.
#   J. Hartley, *Title*, in A. B -- C. D (eds.), *Book*, Place: Publisher, 2020, 217-231.
#   K. Eshleman, *Title*, Cambridge: Cambridge University Press, 2012.
#   S. White, *Title*, Cambridge: CUP, 2020. (= 2020a)
# Authors/editors are separated by " -- "; "^2^" after a year is an edition.
# ---------------------------------------------------------------------------
_INITIALS = r"(?:[A-ZÀ-ÖØ-Þ]\.-?\s?)+"
_NOTE_NAME_RE = re.compile(r"^(?P<init>" + _INITIALS + r")\s*(?P<sur>[^\d,*]+?)$")
_NAME_SEP = re.compile(r"\s+(?:--|–|—|and|&)\s+")
_NOTE_YEAR = r"(?P<year>(?:1[0-9]|20)\d{2}|forthcoming)(?P<ysuf>[a-z])?(?:\^(?P<ed>[^^]+)\^)?"
_NOTE_IMPRINT_RE = re.compile(
    r"(?:^|(?<=[,.*)]))\s*(?P<place>[^:,*()]+?):\s*(?P<pub>[^,()*]+?)"
    r"(?:\s*\((?P<series>[^)]*)\))?\s*,\s*" + _NOTE_YEAR +
    r"(?:\s*,\s*(?P<pages>[^()]+?))?\s*(?:\((?P<paren>[^)]*)\))?\.?\s*$"
)
_ASCII_MAP = str.maketrans({"ß": "ss", "ø": "o", "Ø": "O", "æ": "ae", "œ": "oe", "ð": "d", "þ": "th", "ł": "l", "Ł": "L"})


def _note_names(blob: str):
    """'T. Ferreira-Lund -- M. Pellegrini' -> [(surname, initials)], or None if
    any piece doesn't look like 'I. Surname'."""
    out = []
    for piece in _NAME_SEP.split(blob.strip()):
        m = _NOTE_NAME_RE.match(piece.strip())
        if not m:
            return None
        init = re.sub(r"\.(?=[A-Z])", ". ", m.group("init"))
        sur = m.group("sur").strip()
        out.append((sur, init))
    return out


def _bibtex_names(pairs) -> str:
    parts = []
    for s, i in pairs:
        m = re.match(r"^(.*?)\s+(Jr\.?|Sr\.?)$", s)
        if not i:
            parts.append(s)
        else:
            parts.append(f"{m.group(1)}, {m.group(2)}, {i}" if m else f"{s}, {i}")
    return " and ".join(parts)


def _note_key(pairs, year: str) -> str:
    # drop lowercase particles ("von Hagen" -> hagen), as citations say "Hagen 1961"
    def core(sn: str) -> str:
        return re.sub(r"^(?:(?:von|van|de|der|den|di|da|del|della|le|la|du|dos|zu)\s+)+", "", sn)
    return make_citekey([(_ascii(core(s).translate(_ASCII_MAP)) or "anon", i) for s, i in pairs], year)


def _strip_md(s: str) -> str:
    s = re.sub(r"\\([\'\"\[\]*_#&$%])", r"\1", s)      # markdown escapes: Oupnek\'hat -> Oupnek'hat
    return re.sub(r"\s+", " ", s.replace("*", "")).strip()


def parse_note_entry(raw: str) -> dict | None:
    text = _LINK_RE.sub(r"\1", raw.strip())
    text = re.sub(r"\s+", " ", text)
    head, sep, rest = text.partition(", ")
    if not sep:
        return None
    is_eds = False
    em = re.match(r"^(?P<n>.+?)\s*\((?P<r>eds?)\.?\)$", head)
    if em:
        is_eds, head = True, em.group("n")
    pairs = _note_names(head)
    if not pairs:
        return None

    # Suffix marker "(= 2020a)" distinguishes same-author same-year entries.
    suffix = ""
    sm = re.search(r"\s*\(=\s*(\d{4})([a-z])\)\.?\s*$", rest)
    if sm:
        suffix = sm.group(2)
        rest = rest[: sm.start()].rstrip()

    fields: dict[str, str] = {}
    fields["editor" if is_eds else "author"] = _bibtex_names(pairs)
    entry = {"surnames": [s for s, _ in pairs], "fields": fields}

    def finish(year_raw: str):
        yr = year_raw[:4] if year_raw[:4].isdigit() else year_raw
        fields["year"] = yr
        entry["year"] = yr
        entry["year_raw"] = year_raw
        entry["key"] = _note_key(pairs, year_raw)
        return entry

    # 1. Thesis: *Title*, Diss. Berlin 1961.
    tm = re.match(r"^\*(?P<t>.+?)\*,?\s*Diss\.\s*(?P<place>[^\d]*?)\s*(?P<y>(?:1[0-9]|20)\d{2})\.?$", rest)
    if tm:
        fields.update(entrytype="phdthesis", title=_strip_md(tm.group("t")),
                      type="Diss.", school=tm.group("place").strip() or "")
        return finish(tm.group("y") + suffix)

    # 2. Split title from the container: first ", in " followed by * or Initial.
    cm = re.search(r"\*?,\s+in\s+(?=\*|[A-Z]\.)", rest)
    title_part, cont = (rest[: cm.start()] + ("*" if rest[cm.start()] == "*" else ""), rest[cm.end():]) if cm else (rest, "")

    if cm:
        fields["title"] = _strip_md(title_part)
        # 2a. Journal article: *Journal* vol (Year), pages[; reprinted ...]
        am = re.match(
            r"^\*(?P<j>[^*]+)\*\s+(?P<vol>[^()]+?)\s*\(" + _NOTE_YEAR +
            r"\)\s*,\s*(?P<pages>[^;(]+?)\s*(?:;\s*(?P<after>.*?))?\.?$", cont)
        if am:
            fields.update(entrytype="article", journal=_strip_md(am.group("j")), volume=am.group("vol").strip(),
                          pages=_fix_pages(am.group("pages")))
            if am.group("after"):
                fields["note"] = am.group("after").strip().rstrip(".")
            return finish(am.group("year") + (suffix or am.group("ysuf") or ""))
        # 2b. Chapter: NAMES [(eds.)], *Book*, [series,] Place: Publisher, Year, pages
        nm = re.match(r"^\*(?P<book>.+?)\*(?P<tail>(?:,|\s).*)$", cont)  # container with no editor named
        km = re.match(r"^(?P<names>.+?)\s*(?:\((?P<role>eds?)\.?\))?,\s*\*(?P<book>.+?)\*(?P<tail>(?:,|\s).*)$", cont)
        if nm and not km:
            fields["entrytype"] = "incollection"
            fields["booktitle"] = _strip_md(nm.group("book"))
            return _imprint(nm.group("tail"), fields, finish, suffix)
        if km:
            fields["booktitle"] = _strip_md(km.group("book"))
            names = _note_names(km.group("names"))
            if names:
                if km.group("role"):
                    fields["editor"] = _bibtex_names(names)
                    fields["entrytype"] = "incollection"
                else:
                    fields["bookauthor"] = _bibtex_names(names)
                    fields["entrytype"] = "inbook"
            else:
                fields["entrytype"] = "incollection"
                fields["note"] = "editors not parsed: " + km.group("names")
            return _imprint(km.group("tail"), fields, finish, suffix)

    # 3. Book: *Title*, [extra,] Place: Publisher, Year.
    bm = re.match(r"^\*(?P<t>.+?)\*(?P<tail>(?:,|\s|\.).*)$", rest) if not cm else None
    if bm:
        fields["title"] = _strip_md(bm.group("t"))
        fields["entrytype"] = "book"
        return _imprint(bm.group("tail"), fields, finish, suffix)

    # 4. Anything else: keep author, key and year (last 4-digit year) right.
    ym = list(re.finditer(r"\b((?:1[0-9]|20)\d{2})([a-z])?\b", rest))
    if not ym:
        return None
    fields.update(entrytype="misc", title=_strip_md(title_part)[:200],
                  note="AUTO-PARSE-INCOMPLETE -- verify by hand: " + _strip_md(rest))
    # first year after the title is the publication year in all shapes seen
    return finish(ym[-1].group(1) + suffix)


def _imprint(tail: str, fields: dict, finish, suffix: str):
    tail = tail.strip().lstrip(",").strip()
    doi = re.search(r"\(?(https?://\S+?)\)?\.?$", tail)
    if doi:
        fields["url"] = doi.group(1).rstrip(").")
        tail = tail[: doi.start()].rstrip(" (")
    im = _NOTE_IMPRINT_RE.search(tail)
    if not im:
        ym = list(re.finditer(r"\b((?:1[0-9]|20)\d{2}|forthcoming)\b", tail))
        if not ym:
            return None
        fields["note"] = "imprint not recognised -- complete by hand: " + _strip_md(tail)
        return finish(ym[-1].group(1) + suffix)
    fields["address"] = im.group("place").strip()
    fields["publisher"] = im.group("pub").strip()
    pre = tail[: im.start()].strip(" ,.")
    ser = (im.group("series") or "").strip()
    if ser:
        fields["series"] = ser
    sp = re.fullmatch(r"\((.*)\)", pre)
    if sp and "series" not in fields:
        fields["series"] = sp.group(1).strip()
    elif pre:
        fields["note"] = _strip_md(pre)
    if im.group("ed"):
        fields["edition"] = im.group("ed")
    if im.group("pages"):
        fields["pages"] = _fix_pages(im.group("pages"))
    if im.group("paren") and not fields.get("url"):
        fields["note"] = (fields.get("note", "") + " " + im.group("paren")).strip()
    return finish(im.group("year") + (im.group("ysuf") or "") + suffix)



# ---------------------------------------------------------------------------
# "Place Year" note style (no publisher, comma-separated, quoted article titles):
#   K. Dekker, 'The Beginnings of Cosmology', in: A. A. Grant (ed.), *Cambridge Companion*, Cambridge 1999, 45--65.
#   L. Allais, 'Title', *South African Journal of Philosophy* 35/4, 2016, 537--545.
#   J. Barnes, *The Presocratic Philosophers*, 2nd edn, New York 1982.
#   --- *Moses the Egyptian*, Cambridge 1997.            (--- = same author(s) as above)
#   Aristotle, *Metaphysica*, W. Jaeger (ed.), Oxford 1957.   (primary source: cited by editor)
# Strict on purpose: returns None unless the entry has this exact shape, so the
# other parsers still see everything else.
# ---------------------------------------------------------------------------
_PI = r"[A-ZÀ-ÖØ-Þ]"
_PLACE_INIT = r"(?:" + _PI + r"\.-?\s*)+"
_PLACE_NAME_RE = re.compile(r"^(?P<init>" + _PLACE_INIT + r")(?P<sur>[^\d,*'’(]+?)$")
_PLACE_YEAR_RE = re.compile(
    r"^(?P<place>[A-ZÀ-ÖØ-Þ][^\d*:]*?)\s+(?P<y>(?:1[0-9]|20)\d{2})(?:--(?P<y2>\d{2,4}))?(?P<ysuf>[a-z])?(?:\s*\\?\[(?P<orig>\d{4})\\?\])?$")
_PLACE_STATE: dict = {"pairs": None, "cite": None}


def _place_pairs(blob: str, bare: bool = False):
    """'A. A. Grant' / 'G. Rossetto, G. Ferri, & G. Bellandi' -> [(surname, initials)]."""
    out = []
    blob = re.sub(r"^(?:and|&)\s+", "", blob.strip())
    for piece in re.split(r"\s*,\s*(?:(?:and|&)\s+)?|\s+(?:and|&)\s+", blob):
        piece = piece.strip()
        if not piece:
            continue
        m = _PLACE_NAME_RE.match(piece)
        if not m:
            if bare and re.fullmatch(r"[A-ZÀ-ÖØ-Þ][^\d,*'’()]*", piece):
                out.append((piece, ""))
                continue
            return None
        init = re.sub(r"\.(?=[A-ZÀ-ÖØ-Þ])", ". ", m.group("init").strip())
        out.append((m.group("sur").strip(), init))
    return out or None


def _place_split_roles(pieces: list[str]):
    """From comma-pieces of an entry tail, pull out 'NAMES (ed./eds)' and
    'trans. NAMES'. Returns (editors, translators, remaining_pieces)."""
    editors = translators = None
    rest = list(pieces)
    for i, p in enumerate(rest):
        m = re.match(r"^(?P<n>.*?)\s*\((?:eds?)\.?\)$", p)
        if m:
            # walk back over preceding pieces that are plain names
            j, names = i, [m.group("n")]
            while j > 0 and _place_pairs(rest[j - 1]) and not re.search(r"\((?:eds?)\.?\)", rest[j - 1]):
                j -= 1
                names.insert(0, rest[j])
            pairs = _place_pairs(", ".join(names))
            if pairs:
                editors = pairs
                rest = rest[:j] + rest[i + 1:]
            break
    for i, p in enumerate(rest):
        m = re.match(r"^trans\.\s+(?P<n>.+)$", p)
        if m:
            pairs = _place_pairs(m.group("n"))
            if pairs:
                translators = pairs
                del rest[i]
            break
    return editors, translators, rest


def _place_tail(pieces: list[str], fields: dict):
    """Read edition / volume / imprint / pages from the comma-pieces after the
    title (roles already removed). Returns (year_raw, ok)."""
    year_raw, got = None, False
    for i, p in enumerate(pieces):
        em = re.match(r"^(\d+)(?:st|nd|rd|th)\s+edn\.?$", p) or re.match(r"^(\d+)\^(?:st|nd|rd|th)\^\s+edn\.?$", p)
        if em:
            fields["edition"] = em.group(1)
            continue
        vm = re.match(r"^Vol\.\s*(.+)$", p)
        if vm and year_raw is None:
            fields["volume"] = vm.group(1).strip()
            continue
        ym = _PLACE_YEAR_RE.match(p)
        if ym and year_raw is None:
            fields["address"] = ym.group("place").strip()
            year_raw = ym.group("y") + (ym.group("ysuf") or "")
            if ym.group("orig"):
                fields["origdate"] = ym.group("orig")
            if ym.group("y2"):
                e2 = ym.group("y2")
                fields["_span_end"] = e2 if len(e2) == 4 else ym.group("y")[: 4 - len(e2)] + e2
                fields["date"] = f"{ym.group('y')}/{fields['_span_end']}"   # biblatex/EDTF range
            pages = ", ".join(pieces[i + 1:]).strip().rstrip(".")
            if pages:
                fields["pages"] = _fix_pages(pages)
            got = True
            break
        # anything else before the imprint is kept as a note
        fields["note"] = (fields.get("note", "") + " " + _strip_md(p)).strip()
    return year_raw, got


def parse_place_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    text = text.rstrip()
    if not text.endswith(".") and not re.search(r"\d$", text):
        return None
    primary = None
    year_override = None
    head_is_editor = False
    # --- authors ----------------------------------------------------------
    if text.startswith("--- ") or text.startswith("---, "):
        pairs = _PLACE_STATE["pairs"]
        if not pairs:
            return None
        rest = text[3:].lstrip(", ")
        head_is_editor = bool(_PLACE_STATE.get("ed"))
    else:
        y0 = re.match(r"^(?P<h>[^,*'‘]+?),\s*(?P<y>(?:1[0-9]|20)\d{2}[a-z]?),\s+(?=['‘*])", text)
        if y0:  # "H. Kraus, 2015, 'Title', ..." -- year given straight after the author
            head, rest, year_override = y0.group("h").strip(), text[y0.end():], y0.group("y")
        else:
            m = re.search(r",\s+(?=\*|'|‘)", text)
            if not m:
                return None
            head, rest = text[: m.start()].strip(), text[m.end():]
        em = re.match(r"^(?P<n>.*?)\s*\((?:eds?)\.?\)$", head)
        if em:
            head, head_is_editor = em.group("n"), True
        pairs = _place_pairs(head)
        if pairs is None:
            # primary-source author without initials ("Aristotle", "Clement of Alexandria")
            if re.fullmatch(r"[A-ZÀ-ÖØ-Þ][^\d,*'’()]*", head) and "." not in head:
                primary = head
            else:
                return None
    fields: dict = {}
    entry_authors = pairs

    # --- title + container ---------------------------------------------
    tm = re.match(r"^['‘](?P<t>.+?),?[’']\s*,?\s+(?=\*|in:)(?P<tail>.*)$", rest)
    if tm:
        title, tail = tm.group("t"), tm.group("tail")
        fields["title"] = _strip_md(title)
        jm = re.match(r"^\*(?P<j>[^*]+)\*,?\s+(?P<vol>[\w./-]+?),\s*(?P<y>(?:1[0-9]|20)\d{2})(?P<ys>[a-z])?(?:,\s*(?P<pages>.+?))?\.?$", tail)
        if jm:
            fields.update(entrytype="article", journal=_strip_md(jm.group("j")))
            vol, _, num = jm.group("vol").partition("/")
            fields["volume"] = vol
            if num:
                fields["number"] = num
            if jm.group("pages"):
                fields["pages"] = _fix_pages(jm.group("pages"))
            year_raw = jm.group("y") + (jm.group("ys") or "")
        else:
            cm = re.match(r"^in:\s*(?P<c>.+?)\.?$", tail)
            if not cm and tail.startswith("*"):   # 'Title' *Series/Container*, Place Year, pages.
                cm = re.match(r"^(?P<c>.+?)\.?$", tail)
            if not cm:
                return None
            # editors (eds) , *Book* , imprint...
            bm = re.match(r"^(?P<eds>.*?)\s*(?:\((?P<role>eds?)\.?\))?,\s*\*(?P<book>.+?)\*(?:,\s*(?P<more>.*))?$", cm.group("c"))
            if bm and bm.group("eds"):
                eds = _place_pairs(bm.group("eds"), bare=True)
                if not eds:
                    return None
                fields["editor"] = _bibtex_names(eds)
            else:
                bm = re.match(r"^\*(?P<book>.+?)\*(?:,\s*(?P<more>.*))?$", cm.group("c"))
                if not bm:
                    return None
            fields.update(entrytype="incollection", booktitle=_strip_md(bm.group("book")))
            year_raw, ok = _place_tail([p.strip() for p in (bm.group("more") or "").split(", ")], fields)
            if not ok:
                # e.g. online reference works: keep the last year in the tail, flag it
                yy = re.findall(r"\b((?:1[0-9]|20)\d{2})\b", bm.group("more") or "")
                if not yy:
                    return None
                year_raw = yy[-1]
                fields["note"] = "imprint not recognised -- complete by hand: " + _strip_md(bm.group("more") or "")
    else:
        bm = re.match(r"^\*(?P<t>.+?)\*,?\s*(?P<tail>.*)$", rest)
        if not bm:
            return None
        fields["title"] = _strip_md(bm.group("t"))
        fields["entrytype"] = "book"
        pieces = [p.strip() for p in bm.group("tail").rstrip(".").split(", ") if p.strip()]
        editors, translators, pieces = _place_split_roles(pieces)
        year_raw, ok = _place_tail(pieces, fields)
        if not ok:
            return None
        if editors:
            if primary or pairs is None:
                pass  # primary source: editor is cited, handled below
            else:
                fields["editor"] = _bibtex_names(editors)
        if translators:
            fields["translator"] = _bibtex_names(translators)
        if primary and editors:
            # ancient work cited by its modern editor(s): "Numenius, Fragments, ed. Des Marais"
            # -> editor-only entry (citations print "Des Marais 1974", not "Numenius 1974"),
            # with the ancient author kept at the front of the title
            entry_authors = editors
            fields["editor"] = _bibtex_names(editors)
            fields["title"] = f"{primary}, {fields['title']}"
        elif primary:
            entry_authors = [(primary, "")]
            fields["author"] = primary
    if "author" not in fields and pairs:
        fields["editor" if head_is_editor else "author"] = _bibtex_names(pairs)
    if year_override:
        if year_raw[:4] != year_override[:4]:
            fields["note"] = (fields.get("note", "") + f" year taken from after the author ({year_override}); imprint says {year_raw}").strip()
        year_raw = year_override
    if primary and "author" in fields and entry_authors is pairs:
        return None
    if pairs:
        _PLACE_STATE.update(pairs=pairs, ed=head_is_editor)
    yr = year_raw[:4]
    fields["year"] = yr
    span_end = fields.pop("_span_end", None)
    return {
        "span_end": span_end,
        "surnames": [s for s, _ in entry_authors],
        "fields": fields,
        "year": yr,
        "year_raw": year_raw,
        "key": _note_key(entry_authors, year_raw),
    }


# ---------------------------------------------------------------------------
# "Surname I. Year: ..." entries (author-year with a colon), usually pasted from Word
# as a bullet list ("-von Arnim H. 1905: *Title*, Leipzig, 1905."):
#   Brennan C. 2006: *Cicero. On Doubt.* Translated by C. Brennan, Indianapolis, 2006.
#   Ziegler J. 2003: «Plato at dinner» in Boyd D. and Gale C. (eds) *Myth, History ...*, Exeter, 2003, 119-138.
#   Aubry-Lassalle C. 2025: '*Title*: subtitle' in Hoffmann A. and Vidal M. (eds), *Book*, Berlin-Boston, 2025, 81-95.
# Strict about the head ("Names Year:"), forgiving about the rest: whatever it cannot
# place (translators, series, "vol. IX") is kept in `note` for the CSL to print and for you to check.
# ---------------------------------------------------------------------------
_COLON_HEAD_RE = re.compile(
    r"^[-–—•]?\s*(?P<names>[^:*«'‘]+?)\s+(?P<year>(?:1[0-9]|20)\d{2})(?P<suf>[a-z])?\s*:\s*(?P<rest>\S.*)$",
    re.S)
_COLON_NAME_RE = re.compile(r"^(?P<sur>[A-Za-zÀ-ÿ][^\d,*]*?)\s+(?P<init>(?:[A-ZÀ-Þ]\.-?\s?){1,4})$")
_COLON_PLACE_RE = re.compile(
    r"^[A-ZÀ-Þ][\w.'’]*(?:(?:\s+and\s+|-|\s+)[A-ZÀ-Þ][\w.'’]*)*$")
_COLON_SPLIT_EXTRA = re.compile(
    r"(?:[,.]\*?|\*)\s+(?=(?:édition|edition|translated|translation|traduction|texte|edited|ed\.|with|introduction|commentary)\b)"
    r"|\s+(?=Vol\.\s*\d)", re.I)


def _colon_names(blob: str):
    out = []
    for piece in re.split(r"\s*,\s*(?:(?:and|&)\s+)?|\s+(?:and|&)\s+", blob.strip()):
        piece = piece.strip()
        if not piece:
            continue
        m = _COLON_NAME_RE.match(piece)
        if not m:
            return None
        out.append((m.group("sur").strip(), re.sub(r"\.(?=[A-Z])", ". ", m.group("init").strip())))
    return out or None


def _colon_clean(s: str, keep_italics: bool = False) -> str:
    s = s.replace("\\@", "@")
    if keep_italics:       # chapter/article titles: *Work titles* inside the quoted title stay italic
        s = re.sub(r"\\([\'\"\[\]_#&$%])", r"\1", s)
        s = re.sub(r"\s+", " ", s).strip()
    else:
        s = _strip_md(s)
    s = s.strip(" ,;")
    if s.endswith(".") and not re.search(r"\b\w{1,2}\.$", s):
        s = s[:-1]
    return s


def parse_colon_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    m = _COLON_HEAD_RE.match(text)
    if not m:
        return None
    pairs = _colon_names(m.group("names"))
    if not pairs:
        return None
    year_raw = m.group("year") + (m.group("suf") or "")
    rest = m.group("rest").strip()
    fields: dict = {}
    notes: list[str] = []
    diag: list[str] = []      # parser doubts: go in `annote` (never printed), not `note`

    um = re.search(r"\s*;?\s*(https?://\S+?)\.?$", rest)
    if um:
        fields["url"] = um.group(1).rstrip(").,;")
        rest = rest[: um.start()].rstrip(" ;,")

    pages = None
    im = re.search(r",?\s*(?P<y>(?:1[0-9]|20)\d{2})(?:\s*,\s*(?P<p>\d+(?:\s*(?:-{1,3}|–)\s*\d+)?))?\s*\.?$", rest)
    before = rest
    if im:
        before = rest[: im.start()]
        pages = im.group("p")
        if im.group("y") != m.group("year"):
            diag.append(f"imprint year {im.group('y')}")
    pm = re.search(r"(?:,\*?|\*,)\s*(?P<p>[^,*]+?)\s*$", before)
    if pm and _COLON_PLACE_RE.match(pm.group("p")) and not re.match(r"(?i)vol", pm.group("p")):
        place = re.sub(r"(?<=[a-z])-(?=[A-Z])", " and ", pm.group("p"))
        fields["address"] = place
        before = before[: pm.start()]
    before = before.strip()

    qm = re.match(r"^(?:«\s*(?P<t1>.+?)\s*»|['‘](?P<t2>.+?)['’])\s+in:?\s+(?P<cont>.+)$", before)
    head_editor = False
    if qm:
        fields.update(entrytype="incollection", title=_colon_clean(qm.group("t1") or qm.group("t2"), keep_italics=True))
        cont = qm.group("cont")
        bm = re.match(r"^(?P<eds>.*?)\s*\((?P<role>eds?)\.?\),?\s*(?P<book>.+)$", cont)
        if bm:
            eds, book = _colon_names(bm.group("eds")), bm.group("book")
            if not eds:
                diag.append("editors not parsed: " + bm.group("eds"))
        else:
            k = cont.find("*")
            eds = _colon_names(cont[:k].strip(" ,")) if k > 0 else None
            book = cont[k:] if k >= 0 else cont
            if eds:
                diag.append("(eds) assumed -- not marked as editors in the typed list")
        if eds:
            fields["editor"] = _bibtex_names(eds)
        parts = re.split(r"\*,\s+\*", book)
        fields["booktitle"] = _colon_clean(parts[0])
        if len(parts) > 1:
            notes.append(_colon_clean(", ".join(parts[1:])))
        if pages:
            fields["pages"] = _fix_pages(pages)
    else:
        fields["entrytype"] = "book"
        sm = _COLON_SPLIT_EXTRA.search(before)
        title = _colon_clean(before[: sm.start()] if sm else before)
        if sm and before[sm.end():].strip():
            notes.append(_colon_clean(before[sm.end():]))
        em = re.search(r"\s+edited(?: and introduced)? by\b.*$", title)
        if em:            # "Cicero the philosopher. Twelve Papers edited and introduced by J. G. F. Powell"
            title = title[: em.start()].strip(" .,")
            head_editor = True
        fields["title"] = title
        if pages:
            diag.append("pages " + pages)
    fields["editor" if head_editor else "author"] = _bibtex_names(pairs) if not head_editor else _bibtex_names(pairs)
    if head_editor:
        fields.pop("author", None)
    if notes:
        fields["note"] = "; ".join(n for n in notes if n)
    if diag:
        fields["diag"] = "; ".join(diag)
    yr = year_raw[:4]
    fields["year"] = yr
    return {"span_end": None, "surnames": [s for s, _ in pairs], "fields": fields,
            "year": yr, "year_raw": year_raw, "key": _note_key(pairs, year_raw)}


# ---------------------------------------------------------------------------
# "Label -- reference" lists, one line per work, the label being what the text cites:
#   Dekker 2009 -- Dekker, Keimpe, "Title," *Book*, edited by Ricardo Ortega, Oxford, 224--251.
#   Beaulieu 1955 -- Beaulieu, Philippe, "Title", Revue des études anciennes 57, 57-85.
#   Albers 1997 -- Albers, Christine, *Title*, Leiden, New York, Köln.
#   Haddad 2004 -- *Title*, edited by Muhammed Ali Haddad, Cambridge.      (no author: label name)
# Lines whose label has no year ("Aetius, *Placita* -- ...": primary-source sigla) are NOT parsed
# here; see is_primary_sigla_line(). When a bibliography is in this format, build_index() uses only
# this parser, so stray paragraphs (a line broken in two by Word) cannot produce junk entries.
# ---------------------------------------------------------------------------
_LABEL_RE = re.compile(
    r'^[-–•]?\s*(?P<sur>[A-ZÀ-Þ][^\d:*"„“]*?)\s*(?P<year>(?:1[0-9]|20)\d{2})(?P<suf>[a-z])?\s+(?:--|–|—)\s+(?P<ref>\S.*)$',
    re.S)
_SIGLA_RE = re.compile(r"^[-–•]?\s*[^\d]{2,80}?\s+(?:--|–|—)\s+\S", re.S)
_LABEL_PLACES = set("""Oxford Chichester Wiesbaden Basel Leiden Boston Köln Cambridge Hamburg Stuttgart Darmstadt Berlin Paris
Baden-Baden Beirut London Edinburgh Turnhout Leipzig Bristol Napoli Naples Exeter Indianapolis Tübingen Göttingen München
Munich Wien Vienna Heidelberg Frankfurt Princeton Chicago Toronto Rome Roma Milano Milan Firenze Florence Brussels Bruxelles
Leuven Louvain Torino Turin Amsterdam Mainz Bonn Freiburg Zürich Zurich Utrecht Madrid Barcelona Jena Dublin Washington
Philadelphia Baltimore Ithaca Berkeley Tokyo Cairo Istanbul Geneva Genève Lyon Strasbourg Louvain-la-Neuve Notre Dame
Buffalo Turnhout Münster Bochum Mannheim Regensburg Würzburg Erlangen Halle Bern Tübingen Padova Pisa Bologna Roma New York
Leiden/Boston""".replace(" ", " ").split())
_LABEL_PLACES |= {"New York", "Notre Dame", "Los Angeles", "San Francisco", "Grand Rapids", "Cambridge (Mass.)",
                  "Cambridge, MA", "Oxford/New York"}
_EDITOR_KW = (r"(?:edited by|ed\. by|edd\.|ed\.|eds\.|Herausgegeben von|herausgegeben von|herausgeben von|"
              r"édité par|édités par)")
_PAGES_ITEM = re.compile(r"^\d+\s*(?:-{1,3}|–)\s*\d+$")


def is_primary_sigla_line(raw: str) -> bool:
    """"Aetius, *Placita* -- Aetiana V ...": a ' -- ' list line whose label carries no year."""
    t = re.sub(r"\s+", " ", raw.strip())
    return bool(_SIGLA_RE.match(t)) and not _LABEL_RE.match(t)


def _label_place(item: str):
    """'Chichester 2016' / 'Köln' -> (place, year or None), or None if item is not a place."""
    m = re.match(r"^(?P<p>.+?)(?:\s+(?P<y>(?:1[0-9]|20)\d{2}))?$", item.strip())
    if m and (m.group("p") in _LABEL_PLACES or all(x in _LABEL_PLACES for x in re.split(r"\s*/\s*", m.group("p")))):
        return m.group("p"), m.group("y")
    return None


def _label_names(blob: str) -> str:
    """'Honora Howell Chase, Zuleika Rowan' / 'G. Galli, E. Ilari' -> 'Chase, Honora Howell and ...'"""
    names = [n.strip() for n in re.split(r"\s*,\s*|\s+(?:and|et|und|&)\s+", blob) if n.strip()]
    return " and ".join(_one_name(n) for n in names)


def _label_peel(items: list[str]):
    """Take trailing page range and place items off the end of an item list."""
    pages = None
    places: list[str] = []
    year = None
    if items and _PAGES_ITEM.match(items[-1]):
        pages = items.pop()
    while items and _label_place(items[-1]):
        p, y = _label_place(items.pop())
        places.insert(0, p)
        year = year or y
    return items, places, pages, year


def parse_label_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    m = _LABEL_RE.match(text)
    if not m:
        return None
    label_sur = m.group("sur").strip()
    year_raw = m.group("year") + (m.group("suf") or "")
    ref = m.group("ref").strip().rstrip(".").strip()
    fields: dict = {}
    diag: list[str] = []
    author = None
    am = re.match(r'^(?P<sur>[^,*"„“]+?),\s+(?P<given>[^,*"„“]+?),\s*(?=["„“*])', ref)
    if am:
        author = (am.group("sur").strip(), am.group("given").strip())
        ref = ref[am.end():]
    editors = ""
    qm = re.match(r'^(?:"|„|“)(?P<t>.+?)(?:"|“|”)\s*,?\s*(?P<tail>.*)$', ref)
    place_year = None
    if qm:
        title = _colon_clean(qm.group("t"))
        tail = qm.group("tail").strip()
        fields["title"] = title
        jm = re.match(r"^\*?(?P<j>[^*\d,]+?)\*?\s+(?P<vol>\d+)(?:,\s*(?P<num>\d+))?\s*(?:\((?P<y>\d{4})\))?,\s*"
                      r"(?P<pages>\d+\s*(?:-{1,3}|–)\s*\d+)$", tail)
        if jm:
            fields.update(entrytype="article", journal=_strip_md(jm.group("j")).strip(" ,"), volume=jm.group("vol"),
                          pages=_fix_pages(jm.group("pages")))
            if jm.group("num"):
                fields["number"] = jm.group("num")
        else:
            fields["entrytype"] = "incollection"
            km = re.search(r"(?:^|[,.*]\s*|\*\s+)" + _EDITOR_KW + r"\s+", tail, re.I)
            if km:
                container, after = tail[: km.start()], tail[km.end():]
            else:
                container, after = tail, ""
            items = [x.strip() for x in (after if km else container).split(", ") if x.strip()]
            items, places, pages, place_year = _label_peel(items)
            if km:
                editors = ", ".join(items)
            else:
                container = ", ".join(items)
            container = _strip_md(container).strip(" ,.")
            vm = re.match(r"^(?P<c>.+?)\s+(?P<v>\d+)$", container)
            if vm:
                container, fields["volume"] = vm.group("c"), vm.group("v")
            fields["booktitle"] = container
            if places:
                fields["address"] = " and ".join(places)
            if pages:
                fields["pages"] = _fix_pages(pages)
    else:
        fields["entrytype"] = "book"
        s = _strip_md(ref)
        items = [x.strip() for x in s.split(", ") if x.strip()]
        items, places, pages, place_year = _label_peel(items)
        if pages:
            items.append(pages)                       # not a page range here, but volumes ("1--2")
        if items and _PAGES_ITEM.match(items[-1]):
            vols = items.pop()
            fields["volumes"] = re.split(r"\s*(?:-{1,3}|–)\s*", vols)[-1]
        title = ", ".join(items)
        em = re.search(r"(?:\.\s+|,\s+|\s+)(?:" + _EDITOR_KW + r"|Texte établi(?: et annoté)?(?: et traduit)? par)\s+(?P<n>.+)$",
                       title, re.I)
        if em:
            editors = em.group("n")
            title = title[: em.start()]
        fields["title"] = _colon_clean(title)
        if places:
            fields["address"] = " and ".join(places)
    if place_year and place_year != m.group("year"):
        diag.append(f"imprint year {place_year}")
    if author:
        fields["author"] = _bibtex_names([author])
        surnames = [label_sur] + ([author[0]] if author[0] != label_sur else [])
    elif editors and fields.get("entrytype") != "incollection":
        fields["editor"] = _label_names(editors)       # edited book cited by its editor ("Haddad 2004")
        surnames = [label_sur]
    else:
        fields["author"] = label_sur
        surnames = [label_sur]
        diag.append("no author name in the typed line: label name used")
    if editors and (author or fields.get("entrytype") == "incollection"):
        fields["editor"] = _label_names(editors)
    if not fields.get("title"):
        fields.update(entrytype="misc", title=label_sur)
        diag.append("AUTO-PARSE-INCOMPLETE: " + _strip_md(m.group("ref")))
    if diag:
        fields["diag"] = "; ".join(diag)
    yr = year_raw[:4]
    fields["year"] = yr
    return {"span_end": None, "surnames": surnames, "fields": fields, "year": yr, "year_raw": year_raw,
            "key": _note_key([(label_sur, "")], year_raw)}


# ---------------------------------------------------------------------------
# "Surname, I. 2012. 'Title'. ..." -- author-date with the year followed by a
# period and the title in SINGLE quotes (British/CUP house style):
#   Fournier, C. 2002. 'Title'. *Journal* 40.3: 281--95.
#   Conti, E. 1986. 'Title'. In G. Ferraro (ed.), *Book*, 101--25. Turin: Tirrenia.
#   Marchand, M. 2012. 'Title'. In Mertens 2012, 297--334.      <- short form: the volume
#   Mertens, C. (ed.) 2012. *Book*. Oxford: Oxford University Press.   is its own entry
# The short form "In Mertens 2012, 297--334" is resolved in build_index() against
# the edited volume in the same list (crossref + booktitle/editor/imprint copied).
# Only entries with a single-quoted title, or an "(ed.)" volume with an italic
# title, are claimed; everything else falls through to the other parsers.
# ---------------------------------------------------------------------------
_QA_RE = re.compile(
    r"^(?P<a>[^\d()]+?)\s*(?P<ed>\((?:eds?|edd)\.?\))?\s+(?P<y>(?:1[5-9]|20)\d\d[a-z]?|[Ff]orthcoming)\.\s+(?P<rest>.+)$",
    re.DOTALL)
_QA_TITLE = re.compile(r"^['‘](?P<t>.+?)['’](?:[.,])?(?:\s+(?=(?:In|in)\s|\*)|\s*$)(?P<tail>.*)$", re.DOTALL)
_QA_PAGES = r"[\divxlc]+(?:\s*(?:--|–|-)\s*[\divxlc]+)?"
_QA_IMPRINT = re.compile(r"^(?P<place>[^:]+?)\s*:\s*(?P<pub>[^:]+?)\.?$")


def _qa_imprint(t: str, fields: dict) -> str:
    """'Oxford: Clarendon Press.' -> address/publisher; returns any unparsed text."""
    t = t.strip(" .")
    m = _QA_IMPRINT.match(t)
    if m and len(m.group("place")) < 60:
        fields["address"], fields["publisher"] = m.group("place").strip(), m.group("pub").strip()
        return ""
    return t


def parse_quoted_ay_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    m = _QA_RE.match(text)
    if not m:
        return None
    blob, is_ed, rest = m.group("a").strip(" ,"), bool(m.group("ed")), m.group("rest").strip()
    tm = _QA_TITLE.match(rest)
    bm = re.match(r"^\*(?P<t>[^*]+?)[.,]?\*\.?\s*(?P<tail>.*)$", rest) if is_ed else None
    if not (tm or bm) or len(blob) > 110:
        return None
    pairs = _ey_names(blob)
    if not pairs or any(not sname for sname, _ in pairs):
        return None
    yr = m.group("y")
    year = "forthcoming" if yr.lower() == "forthcoming" else yr[:4]
    fields: dict = {"year": year}
    fields["editor" if is_ed else "author"] = _ey_flat(pairs)
    entry = {"key": "", "surnames": [sname for sname, _ in pairs], "year": year,
             "year_raw": year + (yr[4:] if yr[:4].isdigit() else ""), "fields": fields}
    if bm:                                          # an edited volume
        fields.update(entrytype="book", title=_py_clean_title(bm.group("t")))
        left = _qa_imprint(bm.group("tail"), fields)
        if left:
            fields["note"] = left
        return _ey_finish(entry)
    fields["title"] = _py_clean_title(tm.group("t"))
    tail = tm.group("tail").strip()
    # journal article: *Journal* 40.3: 281--95. [anything else -> note]
    jm = re.match(r"^\*(?P<j>[^*]+?)[.,]?\*\s*(?P<vol>[^:*]{0,25}?)\s*:\s*(?P<pp>" + _QA_PAGES + r")\.?\s*(?P<x>.*)$", tail)
    if jm:
        fields.update(entrytype="article", journal=jm.group("j").strip(), pages=_fix_pages(jm.group("pp")))
        vol = jm.group("vol").strip(" ,")
        vm = re.match(r"^(\d+)\.(\d+)$", vol)
        if vm:
            fields["volume"], fields["number"] = vm.group(1), vm.group(2)
        elif vol:
            fields["volume"] = vol
        if jm.group("x").strip():
            fields["note"] = _strip_md(jm.group("x").strip())
        return _ey_finish(entry)
    # chapter, short form: In Mertens 2012, 297--334.   /   In Mertens 2012a, 297--334.
    sm = re.match(r"^[Ii]n:?\s+(?P<who>[^,*()]+?)\s+(?P<y>(?:1[5-9]|20)\d\d[a-z]?)\s*,\s*(?P<pp>" + _QA_PAGES + r")\.?$", tail)
    if sm:
        fields.update(entrytype="incollection", pages=_fix_pages(sm.group("pp")))
        who = re.split(r"\s+(?:and|&)\s+|,\s*", sm.group("who").replace(" et al.", ""))
        entry["_xref"] = ([w.strip() for w in who if w.strip()], sm.group("y"))
        fields["diag"] = f"chapter in {sm.group('who')} {sm.group('y')} -- volume not found in the list; add booktitle/editor by hand"
        return _ey_finish(entry)
    # chapter, full form: In G. Ferraro (ed.), *Book*, 101--25. Turin: Tirrenia.
    cm = re.match(r"^[Ii]n:?\s+(?P<eds>.+?)\s*\((?:eds?|edd)\.?\),?\s*\*(?P<bt>[^*]+?)[.,]?\*\s*[,.]?\s*(?P<x>.*)$", tail)
    if cm:
        fields.update(entrytype="incollection", booktitle=_py_clean_title(cm.group("bt")))
        fields["editor"] = _ey_flat(_ey_names(cm.group("eds")))
        x = cm.group("x").strip()
        pm = re.match(r"^(?:pp?\.\s*)?(?P<pp>" + _QA_PAGES + r")\.?\s*(?P<imp>.*)$", x)
        if pm:
            fields["pages"] = _fix_pages(pm.group("pp"))
            x = pm.group("imp")
        left = _qa_imprint(x, fields) if x else ""
        if left:
            fields["note"] = _strip_md(left)
        return _ey_finish(entry)
    return None


def _qa_resolve_xrefs(entries: list[dict]) -> None:
    """'In Mertens 2012, 297--334': point the chapter at the edited volume Mertens (ed.) 2012 in the same list."""
    for e in entries:
        x = e.pop("_xref", None)
        if not x:
            continue
        names, yr = x
        f = e["fields"]
        cands = [v for v in entries if v is not e and v["fields"].get("entrytype") in ("book", "collection")
                 and v["fields"].get("editor") and v["year"] == yr[:4]
                 and all(any(surname_core(n).lower() == surname_core(s).lower() for s in v["surnames"]) for n in names)]
        if len(cands) > 1 and len(yr) > 4:            # "Mertens 2012a": the letter decides
            cands = [v for v in cands if v.get("year_raw") == yr] or cands
        if len(cands) != 1:
            if cands:
                f["diag"] = f"chapter in {' and '.join(names)} {yr} -- {len(cands)} candidate volumes in the list; set crossref by hand"
            continue
        sf = cands[0]["fields"]
        f.pop("diag", None)
        f["crossref"] = cands[0]["key"]
        f["booktitle"] = sf.get("title", "")
        for k in ("editor", "address", "publisher", "series", "number", "volumes"):
            if sf.get(k) and not f.get(k):
                f[k] = sf[k]


# ---------------------------------------------------------------------------
# Note-style references typed "Surname Given, "Title", ..." (a bibliography) or "Surname, 'Title', ..." (the
# full reference in a footnote). Articles, chapters, books and dictionary entries, as in
#   Black Robert, "The New Laws of History", *Renaissance Studies* 1, no. 1 (1987): 126-156
#   Fielding Arthur, "The Platonic Academy of Florence", in *Marsilio Ficino ...*, ed. M. J. B. Ames, V. Reed and
#       M. Dawes (Brill, 2002), 359-376
#   Garfagnini Gian Carlo, "Savonarola ...", in *Giovanni Pico ...*, ed. G. C. Garfagnini, 2 vols. (Olschki, 1997), I, 237-278
#   Karamanolis George, *The Philosophy of Early Christianity*, 2^nd^ ed. (Routledge, 2021)
#   Viti Paolo, *Dati, Agostino*, in *Dizionario biografico degli italiani* (Istituto ..., 1987), vol. 33. <url>
# ---------------------------------------------------------------------------
_SG_PLACES = set(_LABEL_PLACES) | {"The Hague", "Den Haag", "Siena", "Pavia", "Venezia", "Venice", "Lucca", "Verona",
                                  "Genova", "Lausanne", "Malaga", "Málaga", "Berkeley", "Los Angeles", "Leuven", "Fribourg", "Salerno", "Ferrara", "Mirandola", "Lugano"}
_SG_PARTICLES = {"de", "del", "della", "di", "da", "dei", "degli", "van", "von", "der", "den", "du", "des", "la", "le",
                 "dos", "das", "ten", "ter", "al", "el", "ibn", "zu"}
_SG_CAPPART = {"De", "Del", "Della", "Di", "Da", "Van", "Von", "Der", "Den", "Le", "La", "Dos", "Du", "Des", "Ten", "Ter"}
_SG_INIT = r"[A-ZÀ-Þ]\.(?:-[A-ZÀ-Þ]\.)?"
_SG_HEAD = re.compile(r"^(?P<a>(?:(?:ibn|al|el|de|van|von|der|di|del|della|da|du|le|la)\s+)?[A-ZÀ-Þ][^,\"“”*'‘’()\[\]<>]{0,70}?)(?P<dup>(?:,\s*[^,\"“”*'‘’()\[\]<>]{1,70}?)?),\s+(?P<rest>[\"“'‘*].*)$", re.S)
_SG_CONT = r"(?:\*|in\s+\S|[A-ZÀ-Þ][^()*]{0,80}?\s\d)"


def _sg_name(blob: str) -> tuple[str, str] | None:
    toks = blob.split()
    if len(toks) == 2 and toks[0].lower() in _SG_PARTICLES and toks[1][:1].isupper():
        return (blob, "")                                   # "ibn Fātik" (a footnote's surname)
    if any(t in ("and", "&", "et") for t in toks):
        return None                                                 # several authors: not this parser
    if len(toks) >= 2 and re.fullmatch(_SG_INIT, toks[0]):          # "H. Griffith": a footnote's initials + surname
        n = 0
        while n < len(toks) - 1 and re.fullmatch(_SG_INIT, toks[n]):
            n += 1
        return (" ".join(toks[n:]), " ".join(toks[:n]))
    if not toks or re.fullmatch(_SG_INIT, toks[0]) or not (toks[0][0].isupper() or re.match(r"(?:al|el)-[A-ZÀ-Þ]", toks[0])):
        return None
    if len(toks) == 1:
        return (toks[0], "")
    if len(toks) == 2 and toks[0] in _SG_CAPPART:
        return (blob, "")
    i = 2 if (toks[0] in _SG_CAPPART and len(toks) > 2) else 1
    while i < len(toks) - 1 and toks[i].lower() in _SG_PARTICLES:
        i += 2
    return (" ".join(toks[:i]), " ".join(toks[i:]))


def _sg_given_first(blob: str) -> tuple[str, str]:
    """'M. J. B. Ames' / 'Gianfrancesco Pico della Mirandola' / 'J. R. Maia Costa' -> (surname, given)."""
    toks = blob.split()
    if len(toks) == 1:
        return (toks[0], "")
    n = 0
    while n < len(toks) - 1 and re.fullmatch(_SG_INIT, toks[n]):
        n += 1
    if n:
        return (" ".join(toks[n:]), " ".join(toks[:n]))
    i = len(toks) - 1
    while i > 1 and toks[i - 1].lower() in _SG_PARTICLES:
        i -= 1
    return (" ".join(toks[i:]), " ".join(toks[:i]))


def _sg_given_first_list(blob: str) -> list[tuple[str, str]]:
    blob = re.sub(r"\s+et al\.?$", "", blob.strip().rstrip("."))
    return [_sg_given_first(x.strip()) for x in re.split(r",\s*(?:and\s+|&\s+)?|\s+(?:and|&)\s+", blob) if x.strip()]


def _sg_roman(s: str) -> str:
    vals = {"I": 1, "V": 5, "X": 10}
    if s and all(c in vals for c in s):
        tot = 0
        for a, b in zip(s, s[1:] + " "):
            tot += -vals[a] if b in vals and vals[b] > vals[a] else vals[a]
        return str(tot)
    return s


def _sg_title(rest: str):
    """-> (title, tail, quoted) | None; `rest` starts at the opening quote or asterisk."""
    c = rest[0]
    if c == "*":
        m = re.match(r"^\*(?P<t>[^*]+)\*[.,]?\s*(?P<tail>.*)$", rest, re.S)
        return (m.group("t").strip(), m.group("tail").strip(" ,"), False) if m else None
    if c in "\"“":
        for m in re.finditer(r"[\"”]", rest[1:]):
            i = m.start() + 1
            tail = rest[i + 1:]
            if re.match(r"\s*,?\s*" + _SG_CONT, tail):
                return (rest[1:i].rstrip(",. "), tail.strip(" ,"), True)
        m = re.search(r",\s+(?=in\s+(?:\*|[A-ZÀ-Þ]))", rest)          # a closing quote that was never typed
        if m:
            return (rest[1:m.start()].rstrip(",. "), rest[m.end():], True)
        return None
    m = re.search(r"[,.]?['’]{1,2}(?=\s*,?\s*(?:\*|in\s+[*A-ZÀ-Þ]))", rest[1:])      # 'Single-quoted title,'
    if m:
        return (rest[1:1 + m.start()].rstrip(",. "), rest[1 + m.end():].strip(" ,"), True)
    return None


def _sg_imprint(inner: str, f: dict) -> None:
    inner = inner.strip().rstrip(".")
    note = ""
    if ";" in inner:
        inner, note = [x.strip() for x in inner.split(";", 1)]
    ym = re.search(r",?\s*((?:1[3-9]|20)\d\d)(?:\s*[-–]+\s*(\d{2,4}))?\s*$", inner)
    if ym:
        f["year"] = ym.group(1)
        inner = inner[:ym.start()].strip(" ,")
    place, pub = "", inner
    if ":" in inner:
        place, pub = [x.strip() for x in inner.split(":", 1)]
    elif inner in _SG_PLACES or (("/" in inner) and all(x.strip() in _SG_PLACES for x in inner.split("/"))):
        place, pub = inner, ""
    if place:
        f["address"] = place
    if pub:
        f["publisher"] = pub
    if note:
        f["note"] = note[0].upper() + note[1:] + "."


def _sg_ed_names(blob: str) -> str:
    sm = re.match(r"^([^,\s]+),\s+([^,\s]+(?:\s+[^,\s]+)?)\.?$", blob.strip())
    if sm and not re.search(r"\band\b|&", blob) and not re.fullmatch(_SG_INIT, sm.group(1)):
        return _bibtex_names([(sm.group(1), sm.group(2))])          # "Tamcke, Martin"
    return _bibtex_names(_sg_given_first_list(blob))


def _sg_mid(mid: str, f: dict) -> None:
    """Between the title and the imprint: ', 2^nd^ ed.' / ', ed. H. Baron' / ', ed. G. C. Garfagnini, 2 vols.' /
    ', trans. D. Gimaret et al.' / ', by A. Treiger' / ', Series Name 4' / ', 2012' (an online reference)."""
    mid = mid.strip(" ,.") if not re.search(r"\b(?:ed|eds|trans)\.$", mid.strip()) else mid.strip(" ,")
    m = re.search(r"(?:^|,\s*)(\d+)\^?(?:st|nd|rd|th)?\^?\s+ed\.?$", mid)
    if m:
        f["edition"] = m.group(1)
        mid = mid[:m.start()].strip(" ,")
    m = re.search(r"(?:^|,\s*)(\d+)\s+vols?\.?$", mid)
    if m:
        f["volumes"] = m.group(1)
        mid = mid[:m.start()].strip(" ,")
    m = re.search(r"(?:^|,\s*)((?:1[3-9]|20)\d\d)$", mid)
    if m:
        f["year"] = m.group(1)
        mid = mid[:m.start()].strip(" ,")
    km = re.search(r"(?:^|,\s*)(ed\.|eds\.|edited by|ed\. by|trans\.|translated by|by)\s+(?=\S)", mid)
    if km:
        names, mid = mid[km.end():], mid[:km.start()].strip(" ,")
        kind = km.group(1)
        vm = re.search(r",\s*([IVX]+|\d+)$", names)               # "ed. Richard Goulet, VII": the volume
        if vm:
            f["volume"] = _sg_roman(vm.group(1))
            names = names[:vm.start()]
        if kind.startswith("ed"):
            f["editor"] = _sg_ed_names(names)
        elif kind.startswith("trans"):
            f["translator"] = _sg_ed_names(names)
        else:
            f["bookauthor"] = _sg_ed_names(names)
    if mid:
        sm = re.match(r"^([^\W\d_][^()*]+?)\s+(\d+)$", mid)
        if not sm:
            raise ValueError(mid)           # text we do not understand between title and imprint: not this shape
        f["series"], f["number"] = sm.group(1).strip(), sm.group(2)


def _sg_post(post: str, f: dict, pages: bool = True) -> None:
    """', I, 237-278' / ', 183-217' / ', vol. 33. <https://...>' after the imprint."""
    post = post.strip()
    um = re.search(r"<(https?://[^>\s]+)>", post)
    if um:
        f["url"] = um.group(1)
        post = (post[:um.start()] + post[um.end():]).strip()
    post = post.strip(" .,")
    vm = re.match(r"^,?\s*vol\.\s*(\d+)\b[.,]?\s*(.*)$", post)
    if vm:
        f["volume"] = vm.group(1)
        post = vm.group(2).strip(" .,")
    pm = re.match(r"^,?\s*(?:(?P<v>[IVX]+|\d+),\s*)?(?:pp?\.\s*)?(?P<pg>\d+[a-z]?(?:\s*(?:--+|-|–)\s*\d+[a-z]?)?)\b", post)
    if pm:
        if pm.group("v"):
            f["volume"] = _sg_roman(pm.group("v"))
        f["pages"] = _fix_pages(pm.group("pg"))


def parse_surgiven_entry(raw: str) -> dict | None:
    try:
        return _parse_surgiven(raw)
    except ValueError:
        return None


def _parse_surgiven(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    text = re.sub(r"\*([^*]+)\*(\s+[^*]+?)\*([.,:][^*]*)\*", r"*\1\2\3*", text)        # a stray asterisk inside an italic title
    url = ""
    um = re.search(r"\s*<(https?://[^\s>]+)>\.?", text)         # its own parentheses would confuse the imprint match
    if um:
        url = um.group(1)
        text = (text[:um.start()] + text[um.end():]).strip()
    stray = text.count("*") % 2 == 1
    m = _SG_HEAD.match(text)
    if not m or stray:
        return None
    name = _sg_name(m.group("a").strip())
    if not name:
        return None
    dup = m.group("dup").strip(" ,")
    as_editor = dup.lower() in ("ed.", "eds.", "ed", "eds")
    if as_editor:
        dup = ""
    if dup and sorted(dup.split()) != sorted(m.group("a").split()):
        return None                                  # a second author or something else: not this shape
    t = _sg_title(m.group("rest"))
    if not t:
        return None
    title, tail, quoted = t
    sn, given = name
    f: dict = {"editor" if as_editor else "author": _bibtex_names([(sn, given)])}
    entry = {"key": "", "surnames": [sn], "year": "", "year_raw": "", "fields": f}
    tail = tail.strip()

    if quoted and not re.match(r"^in:?\s", tail):
        # journal article: *Journal* 1, no. 1 (1987): 126-156   /   Journal 22 (2008): 1-15   /   *J* 30, 1990: 57--104
        jm = re.match(r"^(?P<j>\*[^*]+\*|[^*(,:]+?)\s+(?P<vol>\d+)(?:,\s*no\.\s*(?P<no>[\w.-]+))?\s*"
                      r"(?:\((?P<y>(?:1[4-9]|20)\d\d[a-z]?)\)|,?\s*(?P<y2>(?:1[4-9]|20)\d\d[a-z]?))\s*:\s*(?P<pg>.+)$", tail)
        if not jm:
            jm2 = re.match(r"^(?P<j>\*[^*]+\*),?\s*(?P<y>(?:1[4-9]|20)\d\d),\s*(?P<pg>\d.*)$", tail)       # *Journal*, 2012, 271-306
            if not jm2:
                return None
            f.update(entrytype="article", title=title, journal=jm2.group("j").strip("* "), year=jm2.group("y"))
            _sg_post(jm2.group("pg"), f)
            return _sg_done(entry, url) if f.get("pages") else None
        f.update(entrytype="article", title=title, journal=jm.group("j").strip("* "), volume=jm.group("vol"))
        if jm.group("no"):
            f["number"] = jm.group("no")
        f["year"] = (jm.group("y") or jm.group("y2"))[:4]
        _sg_post(jm.group("pg"), f)
        if not f.get("pages"):
            return None
        return _sg_done(entry, url)

    if not quoted and not re.match(r"^(?:in\s+)?(?:[^*(),]{3,60}?,\s+)?\*", tail):
        # book: *Title*[, ed. X][, 2^nd^ ed.] (Place: Publisher, Year)
        bm = re.match(r"^(?P<mid>[^()]*?)\s*\((?P<imp>[^()]*)\)\s*(?P<post>.*)$", tail)
        if not bm or not re.search(r"(?:1[3-9]|20)\d\d", bm.group("imp")):
            return None
        f.update(entrytype="book", title=title)
        _sg_mid(bm.group("mid"), f)
        _sg_imprint(bm.group("imp"), f)
        _sg_post(bm.group("post"), f)
        f.pop("pages", None)                          # a pin-point page in a footnote is not the book's extent
        return _sg_done(entry, url)

    # chapter (or dictionary entry): in *Book*[, ed. X][, 2 vols.] (Imprint), 183-217   /   in Name, *Book* (...)
    cm = re.match(r"^(?:in:?\s+)?(?:(?P<ba>[^*(),]{3,60}?),\s+)?\*(?P<bt>[^*]+)\*(?P<mid>[^()]*?)\s*(?:\((?P<imp>[^()]*)\))?\s*(?P<post>[^()]*)$", tail)
    if not cm:
        return None
    if cm.group("imp") is not None and not (re.search(r"(?:1[3-9]|20)\d\d", cm.group("imp")) or quoted):
        return None
    f.update(entrytype="incollection", title=title.replace("*", "") if not quoted else title,
             booktitle=cm.group("bt").strip(" ,."))
    if cm.group("ba"):
        f["bookauthor"] = _sg_ed_names(cm.group("ba"))
    post = cm.group("post")
    if cm.group("imp") is None:
        ym = re.match(r"^\s*,?\s*((?:1[4-9]|20)\d\d)\.?\s*$", post)       # "in *Encyclopaedia ...*, 2012"
        if ym:
            f["year"], post = ym.group(1), ""
    _sg_mid(cm.group("mid"), f)
    if cm.group("imp") is not None:
        _sg_imprint(cm.group("imp"), f)
    elif not f.get("year"):
        entry["_sg_noimprint"] = True
    _sg_post(post, f)
    if entry.get("_sg_noimprint") and not f.get("pages"):
        return None
    if f.get("editor") and not f.get("author") and f["entrytype"] == "incollection":
        return None
    return _sg_done(entry, url)


def _sg_done(entry: dict, url: str = "") -> dict:
    f = entry["fields"]
    if url:
        f["url"] = url
    for k in [k for k, v in f.items() if v == ""]:
        del f[k]
    if not f.get("year"):
        f["diag"] = "no year in the reference -- add it by hand"
    return _ey_finish(entry)


def _sg_resolve_xrefs(entries: list[dict]) -> None:
    """'in *Tradizioni patristiche nell'Umanesimo*, 261-290' (no imprint): take editor, publisher and year from the
    entry of the same list that gives the volume in full."""
    def bt(e):
        return re.sub(r"[^a-z]", "", re.sub(r"\*", "", e["fields"].get("booktitle", "")).lower())
    for e in entries:
        if not e.pop("_sg_noimprint", None):
            continue
        f = e["fields"]
        src = [v for v in entries if v is not e and not v.get("_sg_noimprint") and bt(v) == bt(e) and v["fields"].get("publisher")]
        if len(src) >= 1:
            sf = src[0]["fields"]
            for k in ("editor", "address", "publisher", "year", "volumes", "edition"):
                if sf.get(k) and not f.get(k):
                    f[k] = sf[k]
            f["diag"] = f"imprint of the volume taken from {src[0]['key']} -- check"
        else:
            f["diag"] = "volume given without an imprint and not found in the list -- add editor, publisher and year by hand"
        if f.get("year"):
            _cn_rekey(e)


# ---------------------------------------------------------------------------
# Chicago notes-bibliography entries, as typed in a returned chapter:
#   Surname, Given. 'Article title'. *Journal* 59, no. 3 (2021): 429--56.
#   Surname, Given, and Given Surname. 'Chapter'. In *Book*, edited by A B and C D. Publisher, 2019.
#   Surname, Given. *Book Title*. Series Name 4. Publisher, 1979.     (also "Edited by", "Translated by", "2nd ed.", "3 vols.")
# No year after the author and no place of publication.
# ---------------------------------------------------------------------------
_CNB_HEAD = re.compile(r"^(?P<a>(?:[^'‘*\"“]|(?<=\w)'(?=\w)){3,160}?)\.\s+(?P<rest>['‘*].*)$", re.S)
_CNB_YEAR = r"(?:1[3-9]|20)\d\d(?:/(?:1[3-9]|20)\d\d)?"
_CNB_IMPRINT = re.compile(r"^(?P<pub>.+?),\s*(?P<y>" + _CNB_YEAR + r")(?:,\s*(?P<pg>\d+[a-z]?(?:\s*(?:--+|–|-)\s*\d+[a-z]?)?))?\.?"
                          r"(?:\s+(?P<url>https?://\S+?)\.?)?$")


def _cnb_names_first(a: str):
    a = re.sub(r",?\s*(?:ed\.? and trans|eds|ed|trans)$", "", a.strip()).strip(" ,")
    parts = [p for p in re.split(r",?\s+and\s+", a) if p.strip()]
    pairs = []
    for i, p in enumerate(parts):
        if i == 0 and "," in p:
            sn, g = p.split(",", 1)
            pairs.append((sn.strip(), g.strip()))
        elif i == 0:
            pairs.append((p.strip(), ""))
        else:
            pairs.append(_sg_given_first(p.strip()))
    return pairs


def _cnb_split_imprint(tail: str):
    """Rightmost sentence boundary after which the rest is 'Publisher, Year[, pages]' -> (mid, match)."""
    cuts = [m.end() for m in re.finditer(r"\.\s+", tail)]
    for c in reversed(cuts):
        m = _CNB_IMPRINT.match(tail[c:].strip())
        if m and m.group("pub").count("(") == m.group("pub").count(")"):
            return tail[:c].strip().rstrip("."), m
    m = _CNB_IMPRINT.match(tail.strip())
    if m and m.group("pub").count("(") == m.group("pub").count(")"):
        return "", m
    return None


def _cnb_mid(mid: str, f: dict) -> bool:
    mid = mid.strip(" ,.")
    for _ in range(8):
        if not mid:
            return True
        m = re.match(r"^,?\s*(?:vol\.|Vol\.)\s*([IVX]+|\d+)\s*[.,]?\s*(.*)$", mid)
        if m:
            f["volume"] = _sg_roman(m.group(1))
            mid = m.group(2).strip(" ,.")
            continue
        m = re.match(r"^,?\s*(\d+)(?:st|nd|rd|th)\s+ed\.?\s*(.*)$", mid)
        if m:
            f["edition"] = m.group(1)
            mid = m.group(2).strip(" ,.")
            continue
        m = re.match(r"^,?\s*(\d+)\s+vols?\.?\s*(.*)$", mid)
        if m:
            f["volumes"] = m.group(1)
            mid = m.group(2).strip(" ,.")
            continue
        m = re.match(r"^,?\s*(?:[Ee]dited by|[Ee]d\. by)\s+(.+?)(?=\.\s+(?:Translated|Edited|Vol\.|\d+(?:st|nd|rd|th)\s+ed|\d+\s+vols?)|,\s*(?:vol\.|by |edited)|$)\.?\s*(.*)$", mid, re.S)
        if m:
            f["editor"] = _bibtex_names(_sg_given_first_list(m.group(1)))
            mid = m.group(2).strip(" ,.")
            continue
        m = re.match(r"^,?\s*(?:[Tt]ranslated by|[Tt]rans\.)\s+(.+?)(?=\.\s+(?:Translated|Edited|Vol\.|\d+(?:st|nd|rd|th)\s+ed|\d+\s+vols?)|,\s*(?:vol\.|by |edited)|$)\.?\s*(.*)$", mid, re.S)
        if m:
            f["translator"] = _bibtex_names(_sg_given_first_list(m.group(1)))
            mid = m.group(2).strip(" ,.")
            continue
        m = re.match(r"^,?\s*by\s+(.+?)(?=\.\s+(?:Translated|Edited|Vol\.|\d+(?:st|nd|rd|th)\s+ed|\d+\s+vols?)|,\s*(?:vol\.|by |edited)|$)\.?\s*(.*)$", mid, re.S)
        if m:
            f["bookauthor"] = _bibtex_names(_sg_given_first_list(m.group(1)))
            mid = m.group(2).strip(" ,.")
            continue
        m = re.match(r"^([^\W\d_].*?)\s+(\d+)$", mid)
        if m and "series" not in f:
            f["series"], f["number"] = m.group(1).strip(), m.group(2)
            return True
        return False
    return False


def parse_chicago_nb_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", raw.strip())
    m = _CNB_HEAD.match(text)
    if not m:
        return None
    a = m.group("a")
    if re.search(r"\b(?:1[3-9]|20)\d\d\b", a):                      # an author-date entry ("Smith, J. 2010. ...")
        return None
    pairs = _cnb_names_first(a)
    if not pairs or any(not sn for sn, _ in pairs):
        return None
    role = re.search(r",\s*(ed\.? and trans|eds|ed|trans)$", a.strip())
    rest = m.group("rest")
    f: dict = {}
    entry = {"key": "", "surnames": [sn for sn, _ in pairs], "year": "", "year_raw": "", "fields": f}
    names = _bibtex_names(pairs)
    if role:
        f["editor"] = names
        if "trans" in role.group(1):
            f["translator"] = names
    else:
        f["author"] = names

    quoted = rest[0] in "'‘"
    if quoted:
        tm = None
        for c in re.finditer(r"['’](?=\.(?:\s|$))", rest[1:]):
            after = rest[1 + c.end() + 1:].lstrip()
            if after.startswith("*") or after.startswith("In ") or not after:
                tm = c
                break
        if not tm:
            return None
        title = rest[1:1 + tm.start()]
        tail = rest[1 + tm.end() + 1:].strip()
    else:
        im = re.match(r"^\*([^*]+)\*(?:\s*\(\*([^*]+)\*\))?\.?\s*(.*)$", rest)
        if not im:
            return None
        title = im.group(1).strip() + (f" ({im.group(2)})" if im.group(2) else "")
        tail = im.group(3).strip()
    f["title"] = title.strip()

    if quoted and tail.startswith("*"):                              # article
        jm = re.match(r"^\*(?P<j>[^*]+)\*\s*(?P<vol>\d+)?(?:,\s*nos?\.?\s*(?P<no>\d+(?:--\d+)?))?\s*\((?P<y>" + _CNB_YEAR + r")\)\s*(?::\s*(?P<pg>[\d]+[a-z]?(?:\s*(?:--+|–|-)\s*\d+[a-z]?)?))?\.?\s*(?P<x>.*)$", tail)
        if not jm:
            return None
        f.update(entrytype="article", journal=jm.group("j").strip(), year=jm.group("y")[-4:])
        if jm.group("vol"):
            f["volume"] = jm.group("vol")
        if jm.group("no"):
            f["number"] = jm.group("no")
        if jm.group("pg"):
            f["pages"] = _fix_pages(jm.group("pg"))
        if jm.group("x").startswith("http"):
            f["url"] = jm.group("x").rstrip(".")
        return _cnb_done(entry)

    if quoted and tail.startswith("In "):                            # chapter
        cm = re.match(r"^In\s+\*(?P<bt>[^*]+)\*(?P<rest>.*)$", tail)
        if not cm:
            return None
        f.update(entrytype="incollection", booktitle=cm.group("bt").strip())
    elif not quoted:
        cm = re.match(r"^In\s+\*(?P<bt>[^*]+)\*(?P<rest>.*)$", tail) if tail.startswith("In ") else None
        if cm:                                                       # a dictionary/encyclopaedia entry in italics
            f.update(entrytype="incollection", booktitle=cm.group("bt").strip())
        else:
            f["entrytype"] = "book"
            cm = None
    else:
        return None
    body = cm.group("rest") if cm else tail
    sp = _cnb_split_imprint(body.lstrip(", "))
    if not sp:
        return None
    mid, im = sp
    if not _cnb_mid(mid, f):
        return None
    f["publisher"] = im.group("pub").strip()
    y = im.group("y")
    f["year"] = y[-4:]
    if "/" in y:
        f["note"] = f"Hijri/Gregorian date {y}."
    if im.group("pg") and f["entrytype"] == "incollection":
        f["pages"] = _fix_pages(im.group("pg"))
    if im.group("url"):
        f["url"] = im.group("url")
    return _cnb_done(entry)


def _cnb_done(entry: dict) -> dict:
    f = entry["fields"]
    for k in [k for k, v in f.items() if v == ""]:
        del f[k]
    return _ey_finish(entry)


# ---------------------------------------------------------------------------
# "Surname, Given. "Title" ..." -- Chicago note-bibliography with DOUBLE-quoted titles, as typed by
# authors who mix styles: articles (*Journal* vol, no (year): pages), chapters (In *Book*, edited by ...,
# pages. Place: Publisher, year), books with plain or italic titles, a missing closing quote.
# ---------------------------------------------------------------------------
_DQ_HEAD = re.compile(r"^(?P<a>(?:[^\"“*]|(?<=\w)'(?=\w)){3,160}?)\.\s+(?P<rest>.*)$", re.S)
_DQ_PAGES = r"\d+[a-z]?(?:\s*(?:--+|–|-)\s*\d+[a-z]?)?"


def _dq_imprint(tail: str):
    """'... Place: Publisher, Year[, pp. a-b].' at the END of tail -> (rest, publisher, year, pages) or None."""
    m = re.search(r"(?:^|(?<=[.,]\s)|(?<=\.))\s*(?:(?P<place>[^.:,]+(?:,\s*[^.:,]+)*?):\s*)?(?P<pub>[^.:]+?),\s*(?P<y>" + _CNB_YEAR
                  + r")(?:,\s*(?:pp?\.\s*)?(?P<pg>" + _DQ_PAGES + r"))?\.?\s*$", tail)
    if not m:
        return None
    return tail[:m.start()].strip(" ,."), m.group("pub").strip(), m.group("y"), m.group("pg")


def parse_dq_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", raw.strip().replace('\\"', '"').replace('*"*', '"').replace("“", '"').replace("”", '"'))
    m = _DQ_HEAD.match(text)
    if not m:
        return None
    a = m.group("a")
    if re.search(r"\b(?:1[3-9]|20)\d\d\b", a) or "(" in a:
        return None
    pairs = _cnb_names_first(a)
    if not pairs or any(not sn for sn, _ in pairs) or any(not g for _, g in pairs[:1]):
        return None
    rest = m.group("rest")
    if not rest[:1] in ('"', "*"):         # a plain title: only for "Surname, Givenname." with a spelled-out given name
        if not all(re.fullmatch(r"[^\W\d_][\w'ʿ’\- ]{2,}", g) and "." not in g for _, g in pairs[:1]):
            return None
    f: dict = {}
    entry = {"key": "", "surnames": [sn for sn, _ in pairs], "year": "", "year_raw": "", "fields": f}
    f["author"] = _bibtex_names(pairs)
    quoted = rest.startswith('"')
    if quoted:
        body = rest[1:]
        close = body.find('"')
        if close >= 0:
            title, tail = body[:close], body[close + 1:]
        else:                                           # the closing quote is missing: end at "? In *" / ". In *"
            tm = re.search(r"[.?!](?=\s+(?:In\s+)?\*)", body)
            if not tm:
                return None
            title, tail = body[:tm.end()], body[tm.end():]
        title = title.strip().rstrip(".,")
        tail = tail.strip().lstrip(".,").strip()
        f["title"] = title
        jm = re.match(r"^(?:[Ii]n\s+)?\*(?P<j>[^*]+)\*\s*(?P<vol>\d+)?(?:\s*,\s*(?:no\.?\s*)?(?P<no>\d+(?:[-–]+\d+)?))?\s*"
                      r"(?:\((?P<y>" + _CNB_YEAR + r"|\d+)\))?\s*[:,]?\s*(?P<pg>" + _DQ_PAGES + r")?(?:\s*,\s*(?P<y2>" + _CNB_YEAR + r"))?\.?$", tail)
        if jm and (jm.group("vol") or jm.group("no")) and (jm.group("y") or jm.group("y2")):
            y = jm.group("y") if jm.group("y") and re.fullmatch(_CNB_YEAR, jm.group("y")) else jm.group("y2")
            no = jm.group("no")
            if jm.group("y") and not re.fullmatch(_CNB_YEAR, jm.group("y")):      # "90 (1):3-31, 2015": the bracket is the issue
                no = jm.group("y")
            f.update(entrytype="article", journal=jm.group("j").strip(), year=y[-4:])
            if jm.group("vol"):
                f["volume"] = jm.group("vol")
            if no:
                f["number"] = no
            if jm.group("pg"):
                f["pages"] = _fix_pages(jm.group("pg"))
            return _cnb_done(entry)
        cm = re.match(r"^In\s+(?P<ed>[^*]+?,\s+)?\*(?P<bt>[^*]+)\*(?P<r>.*)$", tail) or \
            re.match(r"^In\s+(?P<bt>[^*,]+?)(?P<r>,.*)$", tail) or re.match(r"^\*(?P<bt>[^*]+)\*(?P<r>.*)$", tail)
        if not cm:
            return None
        f.update(entrytype="incollection", booktitle=cm.group("bt").strip().rstrip("."))
        r = cm.group("r").lstrip(" ,.")
        imp = _dq_imprint(r)
        if imp:
            r, pub, y, pg = imp
        else:
            ym = re.search(r"(?:^|,\s*)(" + _CNB_YEAR + r")\.?\s*$", r)                # "*Beyruni'ye Armağan*, 1974."
            if not ym:
                return None
            r, pub, y, pg = r[:ym.start()], "", ym.group(1), None
        edm = re.match(r"^(?:[Ee]dited by|[Ee]ds?\.?)\s+(?P<e>.+)$", r.strip(" ,."))
        if edm:
            etext = edm.group("e")
            sp = re.search(r"(?<=[a-zà-ÿ])\.\s+(?=[A-Z])", etext)          # "... Skinner. Ideas in Context"
            series = ""
            if sp:
                etext, series = etext[:sp.start()], etext[sp.end():].strip(" .")
            pm = re.match(r"^(?P<n>.+?),\s*(?P<p>" + _DQ_PAGES + r")$", etext)
            if pm:
                etext = pm.group("n")
                pg = pg or pm.group("p")
            f["editor"] = _bibtex_names(_sg_given_first_list(etext))
            if series:
                f["series"] = series
        elif cm.groupdict().get("ed"):
            f["editor"] = _bibtex_names(_sg_given_first_list(cm.group("ed").strip(" ,")))
        elif r.strip(" ,."):
            pm = re.fullmatch(_DQ_PAGES, r.strip(" ,."))
            if pm:
                pg = pg or r.strip(" ,.")
            else:
                return None
        if pub:
            f["publisher"] = pub
        f["year"] = y[-4:]
        if pg:
            f["pages"] = _fix_pages(pg)
        return _cnb_done(entry)

    # books: *Title* or a plain title
    im = re.match(r"^\*(?P<t>[^*]+)\*\s*[.,]?\s*(?P<r>.*)$", rest)
    if im:
        title, r = im.group("t").strip().rstrip("."), im.group("r")
    else:
        plain = re.match(r"^(?P<t>.+?)(?:\.\s+(?=(?:Edited|Translated|Second|Third|\d+(?:st|nd|rd|th))\b)|,\s*(?=" + _CNB_YEAR + r"\.?$)|\.\s+(?=[A-Z][^.:]+:\s))(?P<r>.*)$", rest)
        if not plain:
            return None
        title, r = plain.group("t").strip(), plain.group("r")
    if not title or "*" in title:
        return None
    f["title"] = title
    f["entrytype"] = "book"
    r = r.strip()
    ym = re.fullmatch(r"(" + _CNB_YEAR + r")\.?", r)
    if ym:
        f["year"] = ym.group(1)
        return _cnb_done(entry)
    imp = _dq_imprint(r)
    if not imp:
        return None
    mid, pub, y, pg = imp
    if mid and not _cnb_mid(mid, f):
        em = re.match(r"^(?:[Ss]econd|[Tt]hird|[Ff]ourth|\d+(?:st|nd|rd|th))\s+[Ee]d(?:ition|\.)?$", mid)
        if not em:
            return None
        f["edition"] = {"second": "2", "third": "3", "fourth": "4"}.get(mid.split()[0].lower(), re.sub(r"\D", "", mid.split()[0]))
    em = re.match(r"^(?P<e>Second|Third|Fourth|\d+(?:st|nd|rd|th))\s+[Ee]d(?:ition|\.)?,\s*(?P<p>.+)$", pub)
    if em:
        f["edition"] = {"second": "2", "third": "3", "fourth": "4"}.get(em.group("e").lower(), re.sub(r"\D", "", em.group("e")))
        pub = em.group("p")
    f["publisher"] = pub
    f["year"] = y[-4:]
    return _cnb_done(entry)



_CTR_RE = re.compile(r"^(?P<a>[^()]+?)\s*\((?P<y>\d{4}[a-z]?|forthcoming|n\.d\.)\)\s*,?\s*(?P<rest>.+)$", re.S)
_CTR_Q = {"‘": "’", "“": "”", "'": "'", '"': '"'}


def parse_ctr_entry(raw: str) -> dict | None:
    """Harvard / Cite Them Right as printed: "Author (Year) 'Title', *Journal*, 50(2), pp. 1-20." and
    "Author (Year) 'Chapter', in Ed, A. (ed.) *Book*. Place: Publisher, pp. 1-20." and
    "Author (Year) *Title*. Place: Publisher.". Returns None unless every part is recognized (the general
    parsers then try)."""
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    m = _CTR_RE.match(text)
    if not m:
        return None
    pairs = _py_names(m.group("a").strip().rstrip(","))
    if not pairs or any(len(sn) > 40 or not sn for sn, _ in pairs):
        return None
    ytxt, rest = m.group("y"), m.group("rest").strip()
    year = ytxt[:4] if ytxt[:1].isdigit() else ytxt
    fields: dict[str, str] = {"year": year, "author": " and ".join(f"{sn}, {g}" if g else "{" + sn + "}" for sn, g in pairs)}
    key = make_citekey([(_ascii(sn) or "anon", g) for sn, g in pairs], ytxt)

    def pages(t: str) -> str:
        return re.sub(r"\s*[–—-]+\s*", "--", t.strip())

    def place_pub(t: str) -> bool:
        t = t.strip().rstrip(".")
        mm = re.fullmatch(r"(?P<pl>[^:,]{2,60}):\s*(?P<pub>[^,:]{2,80})(?:,\s*pp?\.\s*(?P<pp>[\d–—-]+))?", t)
        if not mm:
            return False
        fields["address"], fields["publisher"] = mm.group("pl").strip(), mm.group("pub").strip()
        if mm.group("pp"):
            fields["pages"] = pages(mm.group("pp"))
        return True

    q = rest[:1]
    if q in _CTR_Q:                                         # 'Title', then a *Journal* or "in ... *Book*"
        close = _CTR_Q[q]
        i = rest.find(close, 1)
        while q == "'" and i != -1 and i + 1 < len(rest) and rest[i + 1].isalpha():
            i = rest.find("'", i + 1)                      # an apostrophe inside the title
        if i == -1:
            return None
        title = rest[1:i].rstrip(",.")
        after = rest[i + 1:].lstrip(",. ").strip()
        fields["title"] = title
        art = re.fullmatch(r"\*(?P<j>[^*]+)\*,?\s*(?:(?P<v>\d+)\s*(?:\((?P<n>[^)]+)\))?)?(?:,?\s*(?:pp?\.\s*)?(?P<pp>\d+\s*[–—-]\s*\d+|\d+))?\.?", after)
        if art and (art.group("v") or art.group("pp")):
            fields.update({"entrytype": "article", "journal": art.group("j").strip()})
            for k, g in (("volume", "v"), ("number", "n")):
                if art.group(g):
                    fields[k] = art.group(g).strip()
            if art.group("pp"):
                fields["pages"] = pages(art.group("pp"))
            return {"key": key, "surnames": [sn for sn, _ in pairs], "year": year, "year_raw": ytxt, "fields": fields}
        ch = re.fullmatch(r"in\s+(?P<ed>.+?)\s*\((?P<role>eds?|trans)\.?\)\s*,?\s*\*(?P<bt>[^*]+)\*\.?\s*(?P<imp>.+)", after)
        if ch and ch.group("role").startswith("ed"):
            eds = _py_names(ch.group("ed"))
            fields.update({"entrytype": "incollection", "booktitle": ch.group("bt").strip(),
                           "editor": " and ".join(f"{sn}, {g}" if g else sn for sn, g in eds)})
            if place_pub(ch.group("imp")):
                return {"key": key, "surnames": [sn for sn, _ in pairs], "year": year, "year_raw": ytxt, "fields": fields}
        return None
    bk = re.match(r"\*(?P<t>[^*]+)\*\.?\s*(?:\((?P<ed>[^)]*(?:edn|edition|ed\.)[^)]*)\)\.?\s*)?(?P<imp>.*)$", rest)
    if bk:
        fields.update({"entrytype": "book", "title": bk.group("t").strip().rstrip(".,")})
        if bk.group("ed"):
            fields["edition"] = re.sub(r"\s*(edn|edition|ed\.)", "", bk.group("ed")).strip()
        imp = bk.group("imp").strip()
        if not imp or place_pub(imp):
            return {"key": key, "surnames": [sn for sn, _ in pairs], "year": year, "year_raw": ytxt, "fields": fields}
    return None


def parse_bib_entry(raw: str, prev_author: str | None = None) -> dict | None:
    """Dispatcher: the original "Surname, I. (Year), ..." shape first, then
    the Chicago author-date shape ("Surname, First. Year. ...") that many
    authors use -- see parse_chicago_entry()."""
    # note-style ("I. Surname, *Title*, ..., Year") first: its first comma
    # follows a "Surname" that Harvard's "Authors (Year)" regex would
    # otherwise swallow whole, along with the title.
    first = parse_ctr_entry(raw) or parse_dq_entry(raw) or parse_chicago_nb_entry(raw) or parse_surgiven_entry(raw) or parse_label_entry(raw) or parse_colon_entry(raw) or parse_place_entry(raw) or parse_note_entry(raw)
    if first:
        return first
    qa = parse_quoted_ay_entry(raw)
    if qa:
        return qa
    h = parse_harvard_entry(raw)
    # "Surname, Given (Year). ..." with full given names defeats the initials-based Harvard parser
    # (it keeps only the first author and dumps the rest in a note): the dedicated parser goes first then
    head = raw.strip().split("(")[0]
    full_given = bool(re.search(r",\s*[A-ZÀ-Þ][a-zà-ÿʿ]{2,}|\band\s+[A-ZÀ-Þ][a-zà-ÿʿ]{2,}\s", head)) or "," not in head
    if h is None or full_given or h["fields"].get("entrytype") == "misc" or "AUTO-PARSE-INCOMPLETE" in h["fields"].get("note", ""):
        py = parse_parenyear_entry(raw)
        if py:
            return py
    return h or parse_cnotes_entry(raw) or parse_chicago_entry(raw, prev_author) or parse_endyear_entry(raw)


def parse_harvard_entry(raw: str) -> dict | None:
    """Parse one typed reference-list paragraph into a draft entry:
    {"key": ..., "surnames": [...], "year": "1879", "entrytype": "book",
     "fields": {...}}. Returns None if it doesn't even match the basic
     'Author(s) (Year), ...' shape."""
    m = ENTRY_RE.match(raw.strip())
    if not m:
        return None

    year_raw = m.group("year")
    year = re.sub(r"[a-z]$", "", year_raw)
    is_eds = bool(m.group("eds"))
    rest = m.group("rest").strip()
    pairs = split_authors(m.group("authors"))
    if not pairs:
        return None

    fields: dict[str, str] = {"year": year}
    fields["editor" if is_eds else "author"] = bibtex_author_field(pairs)
    key = make_citekey(pairs, year_raw)
    surnames = [s for s, _ in pairs]

    # Quoted title -> article or chapter-in-edited-volume.
    qm = re.match(r'^["“](?P<title>[^"”]+)["”]\s*,?\s*(?P<tail>.*)$', rest, re.DOTALL)
    if qm:
        fields["title"] = qm.group("title").strip()
        tail = qm.group("tail").strip()

        inm = re.match(
            r"^in\s+(?P<editors>.+?)\s*\(eds?\.?\)\s*,\s*\*(?P<booktitle>[^*]+)\*\s*,?\s*(?P<tail2>.*)$",
            tail,
        )
        if inm:
            fields["entrytype"] = "incollection"
            fields["editor"] = inm.group("editors").strip()
            fields["booktitle"] = inm.group("booktitle").strip()
            pm = re.match(r"^(?P<place>[^:]+):\s*(?P<pages>[\d\-–,\s]+)\.?$", inm.group("tail2").strip())
            if pm:
                fields["address"] = pm.group("place").strip()
                fields["pages"] = pm.group("pages").strip().rstrip(".")
            return {"key": key, "surnames": surnames, "year": year, "year_raw": year_raw, "fields": fields}

        am = re.match(r"^\*(?P<journal>[^*]+)\*\s*,\s*(?P<voldata>.+)$", tail)
        if am:
            fields["entrytype"] = "article"
            fields["journal"] = am.group("journal").strip()
            voldata = am.group("voldata").strip().rstrip(".")
            vm = re.match(r"^(?P<vol>[\w.]+)\s*:\s*(?P<pages>[\d\-–]+)$", voldata)
            if vm:
                fields["volume"] = vm.group("vol")
                fields["pages"] = vm.group("pages")
            elif voldata:
                fields["note"] = voldata
            return {"key": key, "surnames": surnames, "year": year, "year_raw": year_raw, "fields": fields}

        fields["entrytype"] = "misc"
        fields["note"] = "AUTO-PARSE-INCOMPLETE -- verify by hand: " + tail
        return {"key": key, "surnames": surnames, "year": year, "year_raw": year_raw, "fields": fields}

    # Italic title, no quotes -> book (or edited volume, if is_eds).
    bm = re.match(r"^\*(?P<title>[^*]+)\*\s*,?\s*(?P<tail>.*)$", rest, re.DOTALL)
    if bm:
        fields["title"] = bm.group("title").strip()
        fields["entrytype"] = "book"
        tail = bm.group("tail").strip().rstrip(".")
        if tail:
            pm = re.match(r"^(?P<place>[^:]+):\s*(?P<pages>[\d\-–]+)$", tail)
            if pm:
                fields["address"] = pm.group("place").strip()
                fields["pages"] = pm.group("pages").strip()
            else:
                fields["address"] = tail
        return {"key": key, "surnames": surnames, "year": year, "year_raw": year_raw, "fields": fields}

    fields["entrytype"] = "misc"
    fields["note"] = "AUTO-PARSE-INCOMPLETE -- verify by hand: " + rest
    return {"key": key, "surnames": surnames, "year": year, "year_raw": year_raw, "fields": fields}


# ---------------------------------------------------------------------------
# Chicago author-date entries:
#   Valenti, Carla. 1990a. "Title." *Journal* 5--6: 58--68.
#   \_\_\_\_. 1990b. *Book title*. Naples: Bibliopolis.
#   \_\_\_\_. 1992. "Chapter." In: *Book*, ed. by A B and C D, 2 vols. Place: Pub., I, 391--398.
# A run of underscores stands for "same author as the previous entry".
# ---------------------------------------------------------------------------
import unicodedata

REPEAT_AUTHOR_RE = re.compile(r"^(?:\\?_){3,}\.?\s*")
CHICAGO_RE = re.compile(
    r"^(?P<authors>.+?)\.?\s+(?P<year>(?:1[0-9]|20)\d{2}[a-z]?)\.\s+(?P<rest>.+)$",
    re.DOTALL,
)
_PAGES = r"(?:[ivxlcdmIVXLCDM]+,\s*)?\d+(?:\s*(?:--|–|-)\s*\d+)?"
_LINK_RE = re.compile(r"\[([^\]]*)\]\(\S+\)")
_PLACE_PUB_END = re.compile(
    r"(?:^|\.\s+|,\s+)(?P<place>[^.:,*]+(?:\s+(?:--|–|—)\s+[^.:,*]+)*):\s*(?P<pub>[^.:*]+?)"
    r"(?:,\s*(?:19|20)\d{2})?(?:,\s*(?P<pages>" + _PAGES + r"))?\.?\s*$"
)
_ROLE_RE = re.compile(r"(?:,\s*|^)(?P<role>ed\. and tr\.|ed\. & tr\.|edited|ed\.|tr\.|translated)\s+by\s+", re.I)


def _plain(s: str) -> str:
    return s.replace("*", "").strip().rstrip(".").strip()


def _ascii(s: str) -> str:
    return re.sub(r"[^A-Za-z]", "", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode())


def _roman_to_int(r: str) -> int:
    vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    total, prev = 0, 0
    for ch in reversed(r.lower()):
        v = vals[ch]
        total += -v if v < prev else v
        prev = max(prev, v)
    return total


def _fix_pages(s: str) -> str:
    return re.sub(r"\s*(?:--|–|-)\s*", "--", s.strip())


def author_of(raw: str) -> str | None:
    """The author blob of a Chicago-style entry (text before '. Year.')."""
    m = CHICAGO_RE.match(raw.strip())
    return m.group("authors").strip() if m else None


def _roles(s: str, fields: dict) -> str:
    """Pull 'ed. by A and B' / 'ed. and tr. by A' / 'tr. by B' out of s,
    filling editor/translator; returns the remainder (a place/publisher tail
    or ''). Names are kept as typed."""
    m = _ROLE_RE.search(s)
    if not m:
        return s
    head, after = s[: m.start()], s[m.end():]
    role = m.group("role").lower()
    # a following ", tr. by X" in the same run
    m2 = re.search(r",\s*(?:tr\.|translated)\s+by\s+", after, re.I)
    tr = None
    if m2:
        tr, after = after[m2.end():], after[: m2.start()] + " ."
    after = after.strip()
    # names run to the end of the sentence
    # the imprint has already been cut off by the caller, so the names run
    # to the end ("Lenn E. Goodman and Richard McGregor" contains ". ")
    names, rest = after, ""
    names = re.sub(r",\s*\d+\s+vols?\.?$", "", names.strip().rstrip(".")).strip()
    if "tr" in role and "ed" in role:
        fields["editor"] = names
        fields["translator"] = names
    elif role.startswith("tr") or role.startswith("translated"):
        fields["translator"] = names
    else:
        fields["editor"] = names
    if tr:
        fields["translator"] = re.sub(r",\s*\d+\s+vols?\.?$", "", tr.strip().rstrip(".")).strip()
    return (head + " " + rest).strip() if head.strip() and not head.strip().startswith("*") else rest


def parse_chicago_entry(raw: str, prev_author: str | None = None) -> dict | None:
    text = _LINK_RE.sub(r"\1", raw.strip())
    if REPEAT_AUTHOR_RE.match(text):
        if not prev_author:
            return None
        text = prev_author + ". " + REPEAT_AUTHOR_RE.sub("", text, count=1)
    m = CHICAGO_RE.match(text)
    if not m:
        return None
    authors = m.group("authors").strip()
    year_raw = m.group("year")
    year = year_raw[:4]
    rest = m.group("rest").strip()
    rest = re.sub(r"[.\s]*\((?:Or\.|Orig\.|published online|first publ)[^)]*\)\.?\s*$", ".", rest)

    people = [a.strip() for a in re.split(r"\s+and\s+", authors) if a.strip()]
    pairs = []
    for a in people:
        if "," in a:
            s, g = a.split(",", 1)
            g = g.strip()
            if re.fullmatch(r"(?:[A-Z]\.?\s?)+", g):
                g = re.sub(r"(?<=[A-Z])(?=\s|$)", ".", g.replace(".", ""))
            pairs.append((s.strip(), g))
        else:
            pairs.append((a, ""))
    author_field = " and ".join(f"{s}, {g}" if g else "{" + s + "}" for s, g in pairs)
    surnames = [s for s, _ in pairs]
    key = make_citekey([(_ascii(s) or "anon", g) for s, g in pairs], year_raw)

    fields: dict[str, str] = {"year": year, "author": author_field}
    entry = {"key": key, "surnames": surnames, "year": year, "year_raw": year_raw, "fields": fields}

    # -- quoted title: article or chapter ------------------------------------
    qm = re.match(
        r'^["“](?P<title>.+?)[.?!,]?["”]\.?\s+(?P<tail>(?:In:?\s|\*|[A-Z]).*)$', rest, re.DOTALL
    )
    if qm:
        fields["title"] = qm.group("title").strip().rstrip(".,")
        tail = qm.group("tail").strip()

        im = re.match(r"^In:?\s+(?P<book>.+)$", tail, re.DOTALL)
        if im:
            body = im.group("book")
            fields["entrytype"] = "incollection"
            pp = _PLACE_PUB_END.search(body)
            if pp:
                fields["address"] = pp.group("place").strip()
                fields["publisher"] = pp.group("pub").strip()
                if pp.group("pages"):
                    pg = _fix_pages(pp.group("pages"))
                    if "," in pg:
                        # "..., Mellen Press, I, 391--398": volume I of a multi-volume work, then pages
                        vol = pg.split(",")[0].strip()
                        fields["volume"] = str(_roman_to_int(vol)) if re.fullmatch(r"[ivxlcdmIVXLCDM]+", vol) else vol
                    fields["pages"] = pg.split(",")[-1].strip()
                body = body[: pp.start()] + "."
            body = _roles(body, fields)
            # what is left before the roles is the book title
            bt = re.split(r",\s*(?:ed\.|edited|tr\.)\s+by\s+", im.group("book"), maxsplit=1)[0]
            bt = re.split(r"\.\s+[A-Z][^.:]*:\s*[^.]*$", bt)[0] if "ed. by" not in im.group("book") else bt
            fields["booktitle"] = _plain(bt)
            if not fields.get("publisher"):
                fields["note"] = "imprint (place: publisher) not recognised -- complete by hand"
            return entry

        am = re.match(
            r"^\*?(?P<journal>[^*:]+?)\*?\s*(?:\((?P<ser>[^)]+)\)\s*)?"
            r"(?P<vol>\d+(?:\s*(?:--|–|-)\s*\d+)?)?(?:\s*\((?P<num>[^)]+)\))?\s*:\s*(?P<pages>[\d\-–—, ]+)\.?$",
            tail,
        )
        if am and am.group("vol"):
            fields["entrytype"] = "article"
            fields["journal"] = _plain(am.group("journal"))
            fields["volume"] = am.group("vol")
            if am.group("num"):
                fields["number"] = am.group("num")
            fields["pages"] = _fix_pages(am.group("pages"))
            return entry

        fields["entrytype"] = "misc"
        fields["note"] = "AUTO-PARSE-INCOMPLETE -- verify by hand: " + tail
        return entry

    # -- italic title first: book ----------------------------------------------
    bm = re.match(r"^\*(?P<title>.+?)\*\.?,?\s*(?P<tail>.*)$", rest, re.DOTALL)
    if bm:
        fields["title"] = bm.group("title").strip().rstrip(".")
        fields["entrytype"] = "book"
        _book_tail(bm.group("tail").strip(), fields)
        return entry

    # -- unformatted: "Title: subtitle, ed. and tr. by X. Place: Publisher." --
    pp = _PLACE_PUB_END.search(rest)
    if pp and pp.start() > 0:
        fields["entrytype"] = "book"
        fields["address"], fields["publisher"] = pp.group("place").strip(), pp.group("pub").strip()
        front = rest[: pp.start()] + "."
        front = _roles(front, fields)
        title = re.split(r",\s*(?:ed\.|edited|tr\.)\s+by\s+", rest[: pp.start()], maxsplit=1)[0]
        fields["title"] = _plain(title)
        fields["note"] = "title not italicised/quoted in the typed list -- check entry type"
        return entry

    fields["entrytype"] = "misc"
    fields["note"] = "AUTO-PARSE-INCOMPLETE -- verify by hand: " + rest
    return entry


# -- Chicago *notes-bibliography* lists: "Surname, Given. *Title*. Place: Publisher, Year." ----------
# (no year after the author; chapters "In *Container*, edited by X, 1--9. Place: Pub, Year.";
#  a short form "In *Celsus and His World*, 327--355." inherits editors/imprint from the full entry)
_CN_HEAD_RE = re.compile(r'^(?P<author>[^"“*]+?)\.\s+(?P<rest>(?:\*|["“]).+)$', re.DOTALL)
_CN_IMPRINT_PLACE = re.compile(
    r"(?:^|\.\s+)(?P<place>[^.:*]+?):\s*(?P<pub>[^.:*]+?),\s*(?P<year>(?:1[0-9]|20)\d\d)[a-z]?\.?\s*$")
_CN_IMPRINT_PUB = re.compile(r"(?:^|\.\s+)(?P<pub>[^.:*]+?),\s*(?P<year>(?:1[0-9]|20)\d\d)[a-z]?\.?\s*$")
_CN_CHAPTER_TAIL = re.compile(
    r"^In\s+\*(?P<c>[^*]+)\*(?P<csub>\s+[^,*]*?)?(?:,\s*edited by\s+(?P<eds>.+?))?(?:,\s*vol\.\s*(?P<vol>\d+))?"
    r",\s*(?P<pages>\d+(?:\s*(?:--|–|-)\s*\d+)?)\.?\s*(?P<imprint>.*)$", re.DOTALL)


def _cn_imprint(s: str):
    """Split a trailing 'Place: Publisher, Year.' off s -> (front, place, publisher, year) or None."""
    s = s.strip()
    m = _CN_IMPRINT_PLACE.search(s) or None
    if m:
        return s[: m.start()].strip(), m.group("place").strip(), m.group("pub").strip(), m.group("year")
    m = _CN_IMPRINT_PUB.search(s)
    if m:
        return s[: m.start()].strip(), "", m.group("pub").strip(), m.group("year")
    return None


def _cn_names(blob: str):
    """'Carleton Paget, James, and Simon Gathercole' -> [(surname, given), ...]; no comma = one-name (ancient/corporate)."""
    parts = [a.strip() for a in re.split(r",?\s+and\s+", blob.strip()) if a.strip()]
    pairs = []
    for i, a in enumerate(parts):
        if "," in a:
            sn, g = a.split(",", 1)
            pairs.append((sn.strip(), g.strip()))
        elif len(parts) > 1 and " " in a:           # "Simon Gathercole" after "Carleton Paget, James"
            g, sn = a.rsplit(" ", 1)
            pairs.append((sn, g))
        else:
            pairs.append((a, ""))
    return pairs


def _cn_front(front: str, fields: dict) -> None:
    """The bits between an italic title and the imprint: In *X* vol. 5; Vol. II, *Y*; Edited/Translated by Z; *Series* 12."""
    f = front.strip()
    m = re.search(r"\bIn\s+\*([^*]+)\*(?:\s+vol\.\s*(\d+))?\.?", f)
    if m:
        fields["entrytype"] = "incollection"
        fields["booktitle"] = m.group(1).strip()
        if m.group(2):
            fields["volume"] = m.group(2)
        f = (f[: m.start()] + " " + f[m.end():]).strip()
    m = re.search(r"\bVol\.\s*([IVXLC\d]+),\s*\*([^*]+)\*\.?", f)
    if m:
        v = m.group(1)
        fields["note"] = "Vol. " + (str(_roman_to_int(v)) if re.fullmatch(r"[IVXLC]+", v) else v) + ": " + m.group(2).strip()
        f = (f[: m.start()] + " " + f[m.end():]).strip()
    m = re.search(r"(Edited and translated|Translated and edited|Edited|Translated)\s+by\s+(?P<n>.+?)(?:\.\s+(?=\*|Vol\.|In\s)|\.?\s*$)", f)
    if m:
        names, kind = m.group("n").strip().rstrip("."), m.group(1)
        if kind.startswith("Edited"):
            fields["editor"] = names
        if "ranslated" in kind:
            fields["translator"] = names
        f = (f[: m.start()] + " " + f[m.end():]).strip()
    series = re.findall(r"\*([^*]+)\*(?:\s+(\d[\d\-–]*))?", f)
    if series:
        name, num = series[-1]
        fields["series"] = name.strip()
        if num:
            fields["number"] = _fix_pages(num)
        if len(series) > 1:
            fields["diag"] = "also in series: " + "; ".join(n + (" " + k if k else "") for n, k in series[:-1])


def parse_cnotes_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    text = re.sub(r"[\s.]*Accessed via [^.]*\.?\s*$", ".", text)
    m = _CN_HEAD_RE.match(text)
    if not m:
        return None
    blob, rest = m.group("author").strip(), m.group("rest").strip()
    is_ed = bool(re.search(r",?\s+eds?$", blob))
    blob = re.sub(r",?\s+eds?$", "", blob)
    if not blob or len(blob) > 120 or re.search(r"\d", blob):
        return None
    pairs = _cn_names(blob)
    names_field = " and ".join(f"{s}, {g}" if g else "{" + s + "}" for s, g in pairs)
    fields: dict[str, str] = {}
    primary = (not is_ed) and all(not g for _, g in pairs)
    if is_ed:
        fields["editor"] = names_field
    else:
        fields["author"] = names_field
    if primary:
        fields["keywords"] = "primary"
    entry = {"key": "", "surnames": [s for s, _ in pairs], "year": "", "year_raw": "", "fields": fields}

    qm = re.match(r'^["“](?P<t>.+?)\s*[.,]?["”]\.?\s*(?P<tail>.*)$', rest, re.DOTALL)
    bm = re.match(r"^\*(?P<t>[^*]+)\*\.?\s*(?P<tail>.*)$", rest, re.DOTALL)
    if qm:
        fields["title"] = qm.group("t").strip().rstrip(".,")
        tail = qm.group("tail").strip()
        cm = _CN_CHAPTER_TAIL.match(tail)
        if cm:
            fields["entrytype"] = "incollection"
            fields["booktitle"] = cm.group("c").strip()
            if cm.group("csub"):
                fields["volume"] = cm.group("csub").strip()
            if cm.group("eds"):
                fields["editor"] = cm.group("eds").strip()
            if cm.group("vol"):
                fields["volume"] = cm.group("vol")
            fields["pages"] = _fix_pages(cm.group("pages"))
            imp = cm.group("imprint").strip()
            if imp:
                r = _cn_imprint(imp)
                if r:
                    _, fields["address"], fields["publisher"], yr = r
                    fields["year"] = yr
            if not fields.get("year"):
                entry["_inherit"] = True            # short form: filled in from the container's own entry
        else:
            am = re.match(r"^\*(?P<j>[^*]+)\*\s*(?P<vol>\d+)(?:,\s*(?P<num>[^()]+?))?\s*\((?P<y>(?:1[0-9]|20)\d\d)\):\s*(?P<pg>[\d\-–—]+)\.?$", tail)
            if not am:
                return None
            fields.update(entrytype="article", journal=am.group("j").strip(), volume=am.group("vol"),
                          pages=_fix_pages(am.group("pg")), year=am.group("y"))
            if am.group("num"):
                fields["number"] = am.group("num").strip()
    elif bm:
        fields["title"] = bm.group("t").strip().rstrip(".")
        fields["entrytype"] = "book"
        r = _cn_imprint(bm.group("tail"))
        if not r:
            return None
        front, fields["address"], fields["publisher"], fields["year"] = r
        _cn_front(front, fields)
    else:
        return None
    if not fields.get("year") and not entry.get("_inherit"):
        return None
    _cn_rekey(entry)
    return entry


def _cn_rekey(entry: dict) -> None:
    f = entry["fields"]
    entry["year"] = entry["year_raw"] = f.get("year", "")
    pairs = [(_ascii(s) or "anon", "") for s in entry["surnames"]]
    entry["key"] = make_citekey(pairs, entry["year"] or "nd")


def _cn_inherit(entries: list[dict]) -> None:
    """Short-form chapters ('In *Celsus and His World*, 327--355.'): copy editors, imprint and year from the
    full entry of that volume, if the list has one."""
    def norm(t): return re.sub(r"[^a-z]", "", re.sub(r"\*", "", t).lower())
    for e in entries:
        if not e.get("_inherit"):
            continue
        f, want = e["fields"], norm(e["fields"].get("booktitle", ""))
        src = next((x for x in entries if x is not e and x["fields"].get("entrytype") == "book" and want
                    and norm(x["fields"].get("title", "")).startswith(want)), None)
        if not src:
            f["diag"] = "container volume not in the list -- add editors/place/publisher/year by hand"
            continue
        sf = src["fields"]
        f["booktitle"] = sf["title"]
        for k in ("editor", "address", "publisher", "year"):
            if sf.get(k) and not f.get(k):
                f[k] = sf[k]
        if not f.get("editor") and sf.get("author"):
            f["editor"] = sf["author"]
        e.pop("_inherit")
        _cn_rekey(e)


# -- "Surname, Given (Year). *Title*, Place." -- full given names, the year in parentheses followed by a period --
_PY_RE = re.compile(
    r"^(?P<a>[^()]+?)\s*\((?P<y>(?:1[0-9]|20)\d\d[a-z]?|forthcoming)\)\s*[.,]?\s*(?P<rest>.+)$", re.DOTALL)
_PY_PAGES = re.compile(r"^(?:[ivxlc]+|\d+)(?:\s*(?:--|–|-)\s*(?:[ivxlc]+|\d+))?(?:\s*,\s*\d+(?:\s*(?:--|–|-)\s*\d+)?)*$", re.I)
_PY_VOL = re.compile(r"^[Vv]ols?\.\s*(?P<v>[IVXLC]+(?:\.\d+)?|\d+)(?::\s*(?P<t>.+))?$")
_PY_PARTICLES = {"de", "des", "du", "van", "von", "der", "den", "del", "della", "di", "la", "le", "al", "el", "ibn", "bar"}


def _py_split_top(s: str) -> list[str]:
    """Split on ', ' outside *italics* and (parentheses)."""
    out, cur, depth, star = [], "", 0, False
    for i, ch in enumerate(s):
        if ch == "*":
            star = not star
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and not star and depth == 0 and s[i + 1:i + 2] == " ":
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _py_names(blob: str) -> list[tuple[str, str]]:
    blob = re.sub(r"\s+et al\.?$", "", blob.strip())
    pairs = []
    flat = [x.strip() for x in re.split(r",\s*|\s+(?:and|&)\s+", blob) if x.strip()]
    if "," in blob and len(flat) >= 3 and all(len(x.split()) >= 2 for x in flat):
        # "C. Ritter, C. Hahn and D. Wolff": a list of Given Surname, not Surname, Given
        return [(" ".join(x.split()[-1:]), " ".join(x.split()[:-1])) for x in flat]
    two = [x.strip() for x in re.split(r"\s+(?:and|&)\s+", blob) if x.strip()]
    if "," not in blob and len(two) == 2 and len(two[0].split()) == 1 and len(two[1].split()) >= 2:
        return [(two[1].split()[-1], two[0]), (two[1].split()[-1], " ".join(two[1].split()[:-1]))]   # "Emile and Jenny Marmorstein"
    for p in [x.strip() for x in re.split(r",?\s+(?:and|&)\s+", blob) if x.strip()]:
        if "," in p:
            sn, g = p.split(",", 1)
            pairs.append((sn.strip(), g.strip()))
            continue
        toks = p.split()
        if len(toks) == 1:
            pairs.append((p, ""))
        elif len(toks) >= 3 and re.fullmatch(r"[A-ZÀ-Þ]\.?", toks[-1]) and not re.fullmatch(r"[A-ZÀ-Þ]\.?", toks[0]):
            pairs.append((toks[0], " ".join(toks[1:])))                # "Hoyland Robert G."
        else:
            i = len(toks) - 1
            while i > 1 and toks[i - 1].lower() in _PY_PARTICLES:
                i -= 1
            pairs.append((" ".join(toks[i:]) if i < len(toks) else toks[-1], " ".join(toks[:i])))
    return pairs


def _py_clean_title(t: str) -> str:
    t = re.sub(r"\*\s+\*", " ", t.strip())                            # "*A:* *B*" -> "*A: B*"
    t = t.replace("**", "")
    if t.count("*") % 2:
        t = t.replace("*", "")
    if t.startswith("*") and t.endswith("*") and t.count("*") == 2:
        t = t[1:-1]
    return t.strip().rstrip(".").strip()


def _py_series(t: str, fields: dict) -> str:
    """Peel a trailing '(Series 12)' off a title; first series -> series/number, others -> diag."""
    m = re.search(r"\s*\(([A-ZÀ-Þ0-9][^()]*)\)\s*$", t)
    if not m:
        return t
    items = [x.strip() for x in m.group(1).split(";")]
    sm = re.match(r"^(.+?)\s+([IVXL\d][\w/.\-]*)$", items[0])
    fields["series"], fields["number"] = (sm.group(1), sm.group(2)) if sm else (items[0], "")
    if not fields["number"]:
        fields.pop("number")
    if len(items) > 1:
        fields["diag"] = "also in series: " + "; ".join(items[1:])
    return t[: m.start()]


def _py_place(tok: str) -> str:
    return re.sub(r"\s*[/&]\s*", " and ", tok.strip().rstrip("."))


def _py_is_place(tok: str) -> bool:
    return bool(tok) and "*" not in tok and not re.search(r"\d", tok) and len(tok.split()) <= 5 and tok[0].isupper()


def parse_parenyear_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    text = re.sub(r"\(eds?\*\.\)", "(eds.)", text)
    text = re.sub(r"\*\.\s+([A-ZÀ-Þ])", r"*, \1", text)               # "*Title*. Mardin." -> "*Title*, Mardin."
    m = _PY_RE.match(text)
    if not m:
        return None
    pairs = _py_names(m.group("a"))
    if not pairs or any(len(s) > 40 for s, _ in pairs):
        return None
    ytxt, rest = m.group("y"), m.group("rest").strip()
    year = ytxt if ytxt == "forthcoming" else ytxt[:4]
    key = make_citekey([(_ascii(s) or "anon", g) for s, g in pairs], ytxt)
    fields: dict[str, str] = {"year": year, "author": " and ".join(f"{s}, {g}" if g else "{" + s + "}" for s, g in pairs)}
    entry = {"key": key, "surnames": [s for s, _ in pairs], "year": year, "year_raw": ytxt, "fields": fields}

    def finish_book(tokens: list[str], etype: str = "book") -> dict:
        toks = list(tokens)
        fields["entrytype"] = etype
        if toks and toks[-1].rstrip(".").lower() == "ph.d. dissertation":
            pass
        thesis = next((i for i, t in enumerate(toks) if re.match(r"(?i)ph\.?\s?d\.? (?:dissertation|thesis)", t)), None)
        if thesis is not None:
            fields["entrytype"], fields["type"] = "phdthesis", "PhD dissertation"
            fields["school"] = ", ".join(toks[thesis + 1:]).rstrip(".")
            toks = toks[:thesis]
        elif len(toks) > 1 and _py_is_place(toks[-1].rstrip(".")):
            fields["address"] = _py_place(toks.pop())
        rest_t = [toks[0]] if toks else []
        for t in toks[1:]:
            vm, em = _PY_VOL.match(t), re.match(r"^(\d+)(?:st|nd|rd|th)\s+ed\.?$", t)
            rm = re.match(r"^(Trans(?:\.|lated)?(?:\s+and\s+ed\.?)?|Ed(?:\.|ited)?(?:\s+and\s+trans\.?)?)\b.*?\bby\s+(.+)$", t)
            if vm:
                fields["volume"] = vm.group("v")
                if vm.group("t"):
                    fields["diag"] = (fields.get("diag", "") + " volume title: " + vm.group("t")).strip()
            elif em:
                fields["edition"] = em.group(1)
            elif rm:
                names = " and ".join(f"{a}, {b}" if b else a for a, b in _py_names(rm.group(2)))
                if rm.group(1).lower().startswith("trans"):
                    fields["translator"] = names
                    if "ed" in rm.group(1).lower():
                        fields["editor"] = names
                else:
                    fields["editor"] = names
            elif re.match(r"^[A-Z][^*]*\s\d[\d/.\-]*$", t) and "series" not in fields:
                sm = re.match(r"^(.+?)\s+(\d[\d/.\-]*)$", t)
                fields["series"], fields["number"] = sm.group(1), sm.group(2)
            else:
                rest_t.append(t)
        title = _py_series(", ".join(rest_t), fields)
        fields["title"] = _py_clean_title(title)
        return entry

    qm = re.match(r'^["“](?P<t>.+?)[,.]?["”]\s*[,.]?\s*(?P<tail>.*)$', rest, re.DOTALL)
    if qm:
        fields["title"] = qm.group("t").strip().rstrip(".,")
        tail = qm.group("tail").strip().rstrip(".")
        im = re.match(r"^in\s+(?P<eds>[^*]+?)\s*\(eds?\.?\)\s*,?\s*(?P<c>.+)$", tail, re.I | re.DOTALL) or \
            re.match(r"^in\s+(?P<c>.+)$", tail, re.I | re.DOTALL)
        if im:
            fields["entrytype"] = "incollection"
            if "eds" in im.groupdict() and im.group("eds"):
                eds = im.group("eds")
                names = " and ".join(f"{a}, {b}" if b else a for a, b in _py_names(eds))
                fields["editor"] = names + (" and others" if re.search(r"\bet al\.?$", eds.strip()) else "")
            cont = im.group("c")
            if cont.count("*") % 2:
                cont = cont.replace("*", "")                  # a stray, unmatched asterisk
            toks = _py_split_top(cont)
            if toks and _PY_PAGES.match(toks[-1]):
                pg = toks.pop()
                if toks and re.fullmatch(r"\d+(?:\s*(?:--|–|-)\s*\d+)?", toks[-1]) and _PY_PAGES.match(toks[-1]):
                    pg = toks.pop() + ", " + pg
                fields["pages"] = re.sub(r"\s*(?:--|–|-)\s*", "--", pg)
            vtoks = [t for t in toks if _PY_VOL.match(t)]
            if vtoks and len(toks) > len(vtoks):
                vm = _PY_VOL.match(vtoks[0])
                fields["volume"] = vm.group("v")
                if vm.group("t"):
                    fields["diag"] = "volume title: " + vm.group("t")
                toks = [t for t in toks if not _PY_VOL.match(t)]
            if len(toks) > 1 and _py_is_place(toks[-1]):
                fields["address"] = _py_place(toks.pop())
            sub = {}
            bt = _py_series(", ".join(toks), sub)
            for k in ("series", "number", "diag"):
                if k in sub:
                    fields[k] = sub[k]
            fields["booktitle"] = _py_clean_title(bt.replace("*", ""))
            if sub.get("diag"):
                fields["diag"] = (fields.get("diag", "") + " " + sub["diag"]).strip()
            return entry
        jm = re.match(r"^\*(?P<j>[^*]+)\*\s*,?\s*(?P<more>.*)$", tail, re.DOTALL)
        if jm:
            toks = [t for t in re.split(r",\s+", jm.group("more")) if t]
            fields["entrytype"], fields["journal"] = "article", jm.group("j").strip().rstrip(",")
            if toks and _PY_PAGES.match(toks[-1]):
                fields["pages"] = re.sub(r"\s*(?:--|–|-)\s*", "--", toks.pop())
            if toks:
                vm = re.match(r"^(\d+)(?:[./](.+))?$", toks[0])
                if vm:
                    fields["volume"] = vm.group(1)
                    if vm.group(2):
                        fields["number"] = vm.group(2)
                else:
                    fields["diag"] = "unparsed volume text: " + toks[0]
            return entry
        fields["entrytype"] = "misc"
        fields["note"] = "AUTO-PARSE-INCOMPLETE -- verify by hand: " + tail
        return entry

    return finish_book(_py_split_top(rest.rstrip(".")))


def _book_tail(tail: str, fields: dict) -> None:
    """After an italic book title: [subtitle.] [ed./tr. by X.] Place: Publisher."""
    tail = tail.strip()
    if not tail:
        return
    pp = _PLACE_PUB_END.search(tail)
    front = tail
    if pp:
        fields["address"], fields["publisher"] = pp.group("place").strip(), pp.group("pub").strip()
        front = tail[: pp.start()]
    front = _roles(front + ".", fields).strip()
    front = _plain(front)
    if front and front.lower() not in ("", "."):
        # leftover text between the title and the imprint is a subtitle
        fields["title"] = fields["title"] + ". " + front



# ---------------------------------------------------------------------------
# "Surname, I., *Title*, Place: Publisher, Year[, p. 1-9]" -- the humanities
# style with the year at the END and no brackets around anything, which is how
# many French/German-trained authors write. Used last, so it never overrides
# a parser that already understands an entry.
# ---------------------------------------------------------------------------
_EY_DASH = r"[-‐‑‒–—]+"
_EY_PUB_WORDS = re.compile(
    r"\b(?:Press|UP|Verlag|Gruyter|Brill|Brepols|Olschki|Hackett|Routledge|Blackwell|Wiley|Springer|Mohr|Siebeck|"
    r"Vandenhoeck|Ruprecht|Teubner|Harvard|Oxford|Cambridge|Princeton|Stanford|Columbia|Yale|Berkeley|Bloomsbury|"
    r"Duckworth|Aschendorff|Steiner|Schwabe|Fayard|Gallimard|Seuil|Vrin|Cerf|Minuit|Gruyter|Lang|Beck|dtv|Reclam|"
    r"Suhrkamp|Fink|Ashgate|Palgrave|Continuum|Penguin|Loeb|Academy|Institut|Institute|Society|Ed\.|Editions?|"
    r"Belles-Lettres|Lettres)\b|\bUP\b|&", re.I)
_EY_EDS = re.compile(r"\s*\((?:eds?\.?|ed\.|edd\.)\)\.?")


def _ey_names(blob: str) -> list[tuple[str, str]]:
    blob = re.sub(r"(?<=\.)(?=[A-ZÀ-Þ])", " ", blob.strip())           # "G.W.Most" -> "G. W. Most"
    blob = re.sub(r"\s+", " ", blob).strip(" ,.")
    return _py_names(blob)


def _ey_flat(pairs) -> str:
    return " and ".join(f"{s}, {g}" if g else "{" + s + "}" for s, g in pairs)


def parse_endyear_entry(raw: str) -> dict | None:
    text = re.sub(r"\s+", " ", _LINK_RE.sub(r"\1", raw.strip()))
    label = None
    lm = re.match(r"^(?P<lab>[A-Z]{2,5})\s*=\s*(?P<rest>.+)$", text)
    if lm:
        label, text = lm.group("lab"), lm.group("rest")
    if re.search(r"^[^,]{1,40},\s+see\s", text) or text.startswith("*"):
        return None
    note = ""
    nm = re.search(r"\s*\((?:also|repr\.?|reprinted)[^)]*\)\.?\s*$", text, re.I)
    if nm:
        note = nm.group(0).strip(" ().")
        text = text[: nm.start()]
    text = text.strip()
    pages = ""
    pm = re.search(r",?\s+pp?\.\s*(?P<p>\d+(?:\s*" + _EY_DASH + r"\s*\d+)?)\s*[.*]*\s*$", text)
    if pm:
        pages = re.sub(r"\s*" + _EY_DASH + r"\s*", "--", pm.group("p"))
        text = text[: pm.start()]
    ym = re.search(r"[,\s]\s*(?P<y>(?:1[5-9]|20)\d\d)(?P<suf>[a-z])?\.?\s*\**\s*$", text)
    if not ym:
        return None
    year = ym.group("y")
    text = text[: ym.start()].rstrip(" ,")
    # author block = everything before the first quoted or italic title
    tm = re.search(r'["“*]', text)
    if not tm or tm.start() < 4:
        return None
    blob, rest = text[: tm.start()].strip(), text[tm.start():].strip()
    pre = ""
    em = re.match(r"^(?P<a>.+?)" + _EY_EDS.pattern + r"\s*,?\s*(?P<pre>[^,]*)$", blob)
    is_ed = False
    if em:
        is_ed, blob, pre = True, em.group("a"), em.group("pre").strip(" .")
    blob = blob.rstrip(" ,:")
    if blob.endswith(".") and not re.search(r"(?<![\w])[A-ZÀ-Þ][a-z]?\.$", blob):
        blob = blob[:-1]
    # "Gherardini, M., Introduction (...) ...": names, then running text that is really part of the title
    spill = ""
    sm = re.match(r"^(?P<n>[^,()]+,\s*(?:[A-ZÀ-Þ][a-z]?\.\s?)+),\s+(?P<x>[A-ZÀ-Þ][a-zà-ÿ]{3,}\b.*)$", blob)
    if sm and not is_ed:
        blob, spill = sm.group("n").strip(), sm.group("x")
    if not blob or len(blob) > 110 or re.search(r"\d", blob):
        return None
    pairs = _ey_names(blob)
    if not pairs or any(not s for s, _ in pairs):
        return None
    fields: dict = {"year": year}
    fields["editor" if is_ed else "author"] = _ey_flat(pairs)
    if label and not is_ed and all(not g for _, g in pairs):
        fields["keywords"] = "primary"
    if label:
        fields["keywords"] = fields.get("keywords", "primary")
    entry = {"key": "", "surnames": [s for s, _ in pairs], "year": year, "year_raw": year + (ym.group("suf") or ""), "fields": fields}
    if pages:
        fields["pages"] = pages
    if note:
        fields["note"] = _strip_md(re.sub(r"^also\s+", "Also ", note, flags=re.I))

    def imprint(t: str):
        """'Berlin/New York: de Gruyter' | 'Jena' | 'De Gruyter' | 'Stanford UP' -> (place, publisher, leftover front)."""
        t = t.strip(" ,.")
        m = re.search(r"(?:^|[,.]\s+)(?P<pl>[^,:.]+?)\s*:\s*(?P<pub>[^:]+?)$", t)
        if m:
            front = t[: m.start()].strip(" ,.")
            pub = re.sub(r",\s*", " / ", m.group("pub").strip(" ,.")) if False else m.group("pub").strip(" ,.")
            return _py_place(m.group("pl")), pub, front
        segs = [x.strip() for x in re.split(r",\s+", t) if x.strip()]
        if not segs:
            return "", "", ""
        last = segs[-1]
        if _EY_PUB_WORDS.search(last):
            return "", last, ", ".join(segs[:-1])
        if _py_is_place(last):
            return _py_place(last), "", ", ".join(segs[:-1])
        return "", "", t

    if spill:
        whole = re.sub(r"\*+", "", spill + " " + rest)
        place, pub, front = imprint(whole)
        if not (place or pub):
            return None
        fields.update(entrytype="book", title=_py_clean_title(front or whole))
        if place:
            fields["address"] = place
        if pub:
            fields["publisher"] = pub
        fields["note"] = (fields.get("note", "") + " title text mixed with italics in the source -- check").strip()
        return _ey_finish(entry)
    qm = re.match(r'^["“](?P<t>.+?)\s*[.,]?["”]\s*[,.]?\s*(?P<tail>.*)$', rest, re.DOTALL)
    bm = re.match(r"^\*(?P<t>[^*]+?)[,.]?\*\s*[,.]?\s*(?P<tail>.*)$", rest, re.DOTALL)
    if qm:
        fields["title"] = _py_clean_title(qm.group("t"))
        tail = qm.group("tail").strip(" ,")
        cm = re.match(r"^in:?\s+(?P<c>.+)$", tail, re.I | re.DOTALL) or \
            re.match(r"^(?P<c>[^*\"“]+?" + _EY_EDS.pattern + r".+)$", tail, re.DOTALL)   # editors with no "in"
        if cm:
            fields["entrytype"] = "incollection"
            c = cm.group("c")
            c = re.sub(r"(?<=\.)(?=[A-ZÀ-Þ])", " ", c)
            em = re.match(r"^(?P<eds>.+?)" + _EY_EDS.pattern + r"\s*,?\s*(?P<cont>.+)$", c, re.DOTALL)
            if em:
                ed_pairs = _py_names(re.sub(r"\s+", " ", em.group("eds")).strip(" ,"))
                fields["editor"] = _ey_flat(ed_pairs)
                c = em.group("cont")
            im = re.match(r"^\*(?P<bt>[^*]+?)[,.]?\*\s*,?\s*(?P<imp>.*)$", c, re.DOTALL)
            if im:
                bt, imp = im.group("bt"), im.group("imp")
            else:                                   # unbalanced asterisk: the last comma segment is the imprint
                c = c.replace("*", "")
                bt, _, imp = c.rpartition(", ")
                if not bt:
                    bt, imp = c, ""
            fields["booktitle"] = _py_clean_title(bt)
            place, pub, front = imprint(imp)
            if place:
                fields["address"] = place
            if pub:
                fields["publisher"] = pub
            if front:
                fields["note"] = (fields.get("note", "") + " " + front).strip()
            return _ey_finish(entry)
        jm = re.match(r"^\*(?P<j>[^*]+?)[,.]?\*\s*,?\s*(?P<vol>\d+)(?:\s*[,.]\s*(?:no\.\s*)?(?P<num>\d+))?\s*[,.]?\s*$", tail)
        if jm:
            fields.update(entrytype="article", journal=jm.group("j").strip(" ,."), volume=jm.group("vol"))
            if jm.group("num"):
                fields["number"] = jm.group("num")
            return _ey_finish(entry)
        return None
    if bm:
        title = _py_clean_title(bm.group("t"))
        tail = bm.group("tail")
        place, pub, front = imprint(tail)
        if not (place or pub):
            return None
        if front and not re.search(r"\b(?:ed\.|eds?\b|[Tt]ranslat|[Ii]ntroduc|[Ee]dited|[Vv]ol\.|[Aa]fterword)", front):
            title = title + " " + front                 # italic span ended early: "*Il razionalismo ...* giovanili"
        elif front:
            fields["note"] = (fields.get("note", "") + " " + front).strip()
        if pre:
            title = pre + ": " + title
        fields["title"] = title
        fields["entrytype"] = "book"
        if place:
            fields["address"] = place
        if pub:
            fields["publisher"] = pub
        return _ey_finish(entry)
    return None


def _ey_finish(entry: dict) -> dict:
    _cn_rekey(entry)
    return entry



def build_index(text: str) -> list[dict]:
    """Parse every entry in the chapter's typed bibliography section into
    the same shape find_candidates()-style matching expects."""
    out = []
    prev_author = None
    _PLACE_STATE.update(pairs=None, ed=False)
    raws = extract_bibliography_entries(text)
    # "Label -- reference" format: parse only the lines that have a year-label (primary-source sigla lines
    # and paragraphs that Word broke in two are skipped instead of being guessed at)
    label_mode = sum(1 for r in raws if _LABEL_RE.match(re.sub(r"\s+", " ", r.strip()))) >= 3
    for raw in raws:
        if label_mode:
            parsed = parse_label_entry(raw)
            if parsed:
                out.append(parsed)
            continue
        parsed = parse_bib_entry(raw, prev_author)
        if parsed:
            out.append(parsed)
        a = author_of(raw) if not REPEAT_AUTHOR_RE.match(raw.strip()) else prev_author
        prev_author = a or prev_author
    _cn_inherit(out)
    _sg_resolve_xrefs(out)
    # Two entries with the same author+year would share a citekey and the second
    # would silently overwrite the first in volume.bib: give them -a/-b suffixes
    # in bibliography order. (A bare "Name 1983" citation then matches both and is
    # reported as ambiguous, which is the honest answer.)
    seen: dict[str, list[dict]] = {}
    for e in out:
        seen.setdefault(e["key"], []).append(e)
    for key, group in seen.items():
        if len(group) > 1:
            for n, e in enumerate(group):
                if e.get("year_raw", e["year"]) == e["year"]:   # no explicit letter already
                    letter = chr(ord("a") + n)
                    e["key"] = key + letter
                    e["year_raw"] = e["year"] + letter
    _qa_resolve_xrefs(out)          # after the a/b suffixes, so crossref names the final key
    return out


_NAME_PARTICLES = r"(?:(?:de|van|von|der|den|des|del|della|di|du|dos|la|le|ten|ter|al|el|ibn)\s+)+"


def surname_core(s: str) -> str:
    """'Van der Linde' -> 'Linde', 'Des Marais' -> 'Marais' (what is left to match on)."""
    return re.sub("^" + _NAME_PARTICLES, "", s.strip(), flags=re.I) or s


def surname_in(surname: str, haystack: str) -> bool:
    """Whole-word match of a citation surname inside an author string:
    'West' must not match 'Westerhof'; 'Linde' matches 'Van der Linde'."""
    core = surname_core(surname).lower()
    return bool(core) and re.search(r"(?<!\w)" + re.escape(core) + r"(?!\w)", haystack.lower()) is not None


def find_candidates(surnames: list[str], year: str, index: list[dict]) -> list[dict]:
    out = []
    for entry in index:
        if entry["year"] != year[:4]:
            continue
        # "Valenti 1990a" must not also match the typed entry for 1990b:
        # when the citation carries a letter suffix, require the same one.
        if len(year) > 4 and entry.get("year_raw", year) != year:
            continue
        if all(any(surname_in(s, es) for es in entry["surnames"] + entry.get("alt_surnames", [])) for s in surnames):
            out.append(entry)
    return out


_PARTICLES = {"de", "del", "della", "di", "da", "dal", "dos", "du", "van", "von", "der", "den", "ten", "ter",
              "le", "la", "el", "al", "af", "zu", "zur", "bin", "ibn", "abu"}
_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}


def _one_name(name: str) -> str:
    """"Daniel De Wilde" -> "De Wilde, Daniel" (BibLaTeX family-first). Left alone: names that
    already contain a comma, {braced} corporate names and single-word names. A capitalised
    particle directly before the surname ("De Wilde", "Van Rossem") belongs to it, as do
    lowercase ones ("de Sauvaÿ", "von Arnim"); "Uy II" -> "Uy, II, Cyril V."."""
    name = name.strip()
    if not name or "," in name or name.startswith("{") or " " not in name:
        return name
    toks = name.split()
    suffix = ""
    if toks[-1].lower() in _SUFFIXES:
        suffix = toks.pop()
    if len(toks) < 2:
        return name
    i = len(toks) - 1                      # index where the family name starts
    while i > 1 and toks[i - 1].lower() in _PARTICLES:
        i -= 1
    family, given = " ".join(toks[i:]), " ".join(toks[:i])
    return f"{family}, {suffix}, {given}" if suffix else f"{family}, {given}"


def normalize_names(value: str) -> str:
    """A BibLaTeX name list: "Family, Given and Family, Given". Accepts the forms the typed
    bibliographies use -- "A B and C D", "A B, C D, and E F" -- and leaves a list that is
    already family-first alone."""
    if "=" in value:
        return value                       # biblatex extended name format (family=..., given=...)
    parts = [x.strip() for x in re.split(r"\s+and\s+", value.strip()) if x.strip()]
    suffix_form = re.compile(r"^[^,]+,\s*(?:Jr\.?|Sr\.?|II|III|IV),\s*[^,]+$")
    if parts and all(suffix_form.match(x) or (x.count(",") == 1 and not x.endswith(",")) for x in parts):
        return value                       # already family-first ("Family, Given" / "Family, Jr., Given")
    if all(x.count(",") == 1 and not x.endswith(",") for x in parts) and any("," in x for x in parts):
        return value                       # already "Family, Given and Family, Given"
    names: list[str] = []
    for x in parts:
        if "," in x and re.search(r",\s*$|,.*,", x):
            names += [y.strip() for y in x.split(",") if y.strip()]    # a comma-separated run
        else:
            names.append(x)
    return " and ".join(_one_name(n) for n in names)


_NOT_A_SENTENCE_END = {"vol", "vols", "st", "dr", "mr", "mrs", "prof", "ed", "eds", "no", "nr", "ca", "cf", "sq",
                       "bk", "pt", "p", "pp", "ff", "tr", "trans", "rev", "repr", "fasc", "ms", "mss", "ibid", "viz",
                       "esp", "i.e", "e.g", "etc", "al"}


def split_subtitle(text: str) -> tuple[str, str]:
    """Split "Main title: subtitle" (or "Main title. Subtitle") at the first delimiter that is not
    inside braces (\\emph{...} etc.). A period only counts when a capitalised word follows and it
    does not end an abbreviation, an initial or an acronym ("Vol.", "J.", "U.S."). Returns
    (title, subtitle); subtitle is "" if there is no split."""
    depth = 0
    for i, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in ":." and text[i + 1:i + 2] == " ":
            if ch == ".":
                before = re.search(r"(\S+)$", text[:i])
                word = before.group(1) if before else ""
                after = text[i + 2:i + 3]
                if (not after.isupper() or not word or word.lower().strip("(\"'") in _NOT_A_SENTENCE_END
                        or re.fullmatch(r"[A-ZÀ-Þ]", word) or "." in word):
                    continue
            main, sub = text[:i].strip(), text[i + 1:].strip()
            if main and sub:
                return main, sub
    return text, ""


_LC_PARTICLE_RE = re.compile(r"^(?:(?:von|vom|van|de|der|den|di|da|del|della|du|dos|zu|zur|le|la|ten|ter|af|av)\s+)+\S")


def brace_particle_names(value: str) -> str:
    """"von Arnim, H." -> "{von Arnim}, H.": a lowercase particle in front of the family name is
    otherwise read by pandoc as a *dropping* particle, which short citations omit ("Arnim 1905")
    and the bibliography moves behind the initials ("Arnim, H. von"). Braced, the whole
    "von Arnim" is the family name: cited "von Arnim 1905", listed "von Arnim, H."."""
    if "=" in value:
        return value
    out = []
    for name in re.split(r"\s+and\s+", value):
        fam, sep, rest = name.partition(",")
        if sep and not fam.lstrip().startswith("{") and _LC_PARTICLE_RE.match(fam.strip()):
            name = "{" + fam.strip() + "}," + rest
        out.append(name)
    return " and ".join(out)


def entry_to_bibtex(parsed: dict) -> str:
    fields = dict(parsed["fields"])
    etype = fields.pop("entrytype", "misc")
    fields.setdefault("note", "")
    if fields.get("date"):          # a year range (1801/1802) replaces the single year
        fields.pop("year", None)
    # the draft marker lives in `annote`, which no CSL style prints; `note` is reserved for text
    # that SHOULD print (reprint info, translators) -- harvard-cite-them-right.csl prints it
    fields["annote"] = "AUTO-GENERATED from typed bibliography -- verify." + (" " + fields.pop("diag") if fields.get("diag") else "")

    # "ed. by Buṭrus Bustānī. 4 vols" -- the extent belongs in `volumes`, not in the editor's name
    for role in ("editor", "translator"):
        m = re.match(r"^(.*?)[.,]?\s+(\d+)\s+vols?\.?$", fields.get(role, ""))
        if m:
            fields[role] = m.group(1).strip()
            fields.setdefault("volumes", m.group(2))
    # editors, translators: "Family, Given and Family, Given" (BibLaTeX name-list form)
    for role in ("editor", "translator", "bookauthor"):
        if fields.get(role):
            fields[role] = normalize_names(fields[role])
    if fields.get("author") and "," not in fields["author"] and not fields["author"].startswith("{"):
        fields["author"] = normalize_names(fields["author"])
    # a name that ends in an initial keeps its period ("Netton, Ian R.")
    for role in ("author", "editor", "translator"):
        if fields.get(role):
            fields[role] = " and ".join(
                re.sub(r"(?<=[\s.])([A-ZÀ-Þ])$", r"\1.", n) for n in re.split(r"\s+and\s+", fields[role]))
    for role in ("author", "editor", "translator", "bookauthor"):
        if fields.get(role):
            fields[role] = brace_particle_names(fields[role])
    # italics in the typed list (*Title*) become BibLaTeX \emph{}
    # (braced, so citeproc's sentence-casing leaves the italic work title as typed)
    for fld in ("title", "booktitle", "journal"):
        if fields.get(fld):
            fields[fld] = re.sub(r"\*([^*]+)\*", r"{\\emph{\1}}", fields[fld])
    # "Main title: subtitle" -> title + subtitle, "Book: subtitle" -> booktitle + booksubtitle
    # (biblatex fields; pandoc's citeproc joins them again with ": ")
    for fld, sub in (("title", "subtitle"), ("booktitle", "booksubtitle")):
        if fields.get(fld) and not fields.get(sub):
            main, rest = split_subtitle(fields[fld])
            if rest:
                fields[fld], fields[sub] = main, rest
    # non-English title -> `langid` (citeproc then keeps it as typed); English title -> brace the
    # proper nouns so sentence case does not lowercase them (see scripts/bibliography/bib_titles.py)
    try:
        import bib_titles
        bib_titles.annotate_fields(fields, protect=True, key=parsed.get("key", ""))
    except Exception:       # never let the heuristic break the import
        pass
    if fields.get("address"):
        # several places ("London -- New York") are a BibLaTeX list: "London and New York"
        fields["address"] = re.sub(r"\s+(?:--+|[\u2013\u2014])\s+|\s*;\s+", " and ", fields["address"])

    order = ["author", "editor", "translator", "date", "year", "title", "subtitle", "booktitle", "booksubtitle", "langid", "journal", "volume", "volumes", "number", "pages", "address", "publisher", "edition", "series", "bookauthor", "school", "type", "url", "origdate", "crossref", "keywords", "note", "annote"]
    lines = [f"@{etype}{{{parsed['key']},"]
    for k in order:
        if k in fields and fields[k]:
            lines.append(f"  {k} = {{{fields[k]}}},")
    lines.append("}")
    return "\n".join(lines)
