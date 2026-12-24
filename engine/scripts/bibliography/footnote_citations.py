#!/usr/bin/env python3
"""
Footnote-style citations for scripts/bibliography/link_citations.py (`--from-footnotes`).

Some papers have no bibliography and no "Author Year" citations: the first
reference to a work is written out in full in a footnote and later ones are
short titles --

    [^1]: W. G. Tennemann, *Geschichte der Philosophie*, 12 volumes, Leipzig, 1798-1819.
    [^7]: L. Varga, "The Origin of the Division ...", *Apeiron* 46 (2013), p. 166-200.
    [^12]: Varga, *Jacob Brucker. Critical History of Philosophy*, 109.

This module finds those references (an author, then an italic or quoted
title), and turns them into `[@key]` / `[@key, pages]`:

  - a FULL reference (it carries a year) is parsed like a bibliography entry
    (scripts/bibliography/parse_bibliography.py) -- or matched to an existing entry in your
    master bib / bib/volume.bib by author + title + year -- and replaced by a
    citation; anything after it ("p. xix: quotation ...") is kept, the page
    becoming the pinpoint
  - a SHORT reference (author + title, no year) is matched, by surname and
    title words, to the full references of the same chapter first, then to the
    master bib / volume.bib
  - primary sources ("Proclus, *In Euclidem*, 68.4-6") match nothing and are
    left alone silently; a modern author (one who also appears in a full
    reference or in a bib entry) whose short title can't be matched is
    reported and highlighted like any other unresolved citation

Like the rest of link_citations it is a heuristic with a report: a
chapter-derived entry is flagged AUTO-GENERATED in its `note` field.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
import unicodedata

import parse_bibliography as bibparse

# every Latin capital, not just Latin-1: "'Ṣiwān al-Ḥikma Cycle of Texts'" is a title too
_CAP = "A-Z" + "".join(chr(c) for r in ((0xC0, 0x250), (0x1E00, 0x1F00)) for c in range(*r) if chr(c).isupper())
_NAME = rf"[{_CAP}][\w'’\-]+"
_PART = r"(?:(?:(?:de|van|von|der|den|du|des|la|le|di|del|della|ten|ter|al|el|ibn)\s+)|(?:al|el)-)*"
_INIT = rf"(?:[{_CAP}]\.\s?){{1,3}}"
_ONE = rf"(?:{_INIT})?{_PART}{_NAME}"
AUTHORS_END = re.compile(
    rf"(?:(?<=[\s(;])|^)(?P<a>{_ONE}(?:(?:\s*,\s*|\s+(?:&|and)\s+){_ONE})*(?:\s+et al\.)?)(?:,\s*eds?\.,|,|\s+in:)\s*$"
)
YEAR_RE = re.compile(r"\b((?:1[4-9]|20)\d\d)(?:\s*(?:--?|–)\s*(\d{2,4}))?([a-z]?)\b")
TITLE_RE = re.compile(r'\*(?P<it>[^*\n]+)\*|"(?P<q>[^"\n]{3,200})"|(?<=,\s)\'(?P<sq>[' + _CAP + r'].{3,200}?)[,.]?\'(?=,?\s+(?:in\s+)?\*|\s*(?:,\s*\d|[;.)]|,\s*and\b|$))')
ABBR_OK = {"vol", "vols", "eds", "ed", "trans", "edn", "ch", "bd", "no", "nr", "ca", "repr", "cf", "pp", "fr"}
LOCATOR = re.compile(
    r"^[,:]?\s*(?:pp?\.\s*)?(?P<pg>(?:\d+|[ivxlc]+)(?:\s*(?:--?|–)\s*(?:\d+|[ivxlc]+))?"
    r"(?:\s*(?:,|and|&)\s*\d+(?:\s*(?:--?|–)\s*\d+)?)*)(?![\w.]*\d)(?=\s*(?:[:;.)]|$|\s))", re.I)
STOP = {"the", "of", "and", "in", "on", "a", "an", "to", "for", "der", "die", "das", "und", "de", "la", "le", "les",
        "des", "du", "et", "von", "zu", "di", "del", "il", "i"}


def _words(t: str) -> list[str]:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w for w in re.findall(r"[a-z0-9Ͱ-Ͽ]+", t) if w not in STOP]


def title_score(cited: str, entry_title: str) -> float:
    a, b = _words(cited)[:8], _words(entry_title)
    if not a or not b:
        return 0.0
    sb = set(b)
    hit = sum(1 for w in a if w in sb)
    return hit / min(len(a), 6) if len(a) >= 3 else hit / len(a) * 0.9


def _surnames(authors: str) -> list[str]:
    authors = re.sub(r"\bet al\.", "", authors)
    out = []
    for part in re.split(r"\s*(?:,|&|\band\b)\s*", authors):
        part = re.sub(rf"^(?:[{_CAP}]\.\s?)+", "", part.strip())
        if part:
            out.append(part)
    return out


def _fix_pages(p: str) -> str:
    return re.sub(r"\s*(?:--?|–)\s*", "--", p.strip())


# ------------------------------------------------------------------------
# finding references
# ------------------------------------------------------------------------

# --- "Surname, Given, YEAR, Title" (the year BEFORE the title), translations cited under the translator
# ("Halevi trans. Hartwig Hirschfeld 1964"), and "Surname, Given. "Title"" (MLA) -----------------------------------------
_GIVEN = rf"(?:{_INIT}|{_NAME})(?:\s+(?:{_INIT}|{_NAME}))*"
_SURGIVEN = rf"{_PART}{_NAME}(?:\s+{_NAME})?,\s*{_GIVEN}"            # "Kogan, Barry S." / "Van Bladel, Kevin"
_TRANS = rf"{_NAME}\s+trans\.\s+(?:{_GIVEN}\s+)?{_NAME}"              # "Halevi trans. Hartwig Hirschfeld"
_DASHES = r"[-–—_]{3,}"                                                # "------, 2009, ..." = the same author again
_YEARX = r"(?:1[4-9]|20)\d\d[a-z]?"
SG_BEFORE = re.compile(
    rf"(?:(?<=[\s(;.])|^)(?P<a>{_TRANS}|{_SURGIVEN}|{_DASHES})\.?(?:,\s*|\s+)(?P<y>{_YEARX})"
    rf"(?:\s*\((?:reprint|repr\.?|rpt\.?)\s*:?\s*(?P<ry>{_YEARX})\))?[,.:]?\s*$")
SG_NOYEAR = re.compile(rf"(?:(?<=[\s(;.])|^)(?P<a>{_SURGIVEN})\.\s*$")
TRANS_YEAR = re.compile(rf"(?<![\w*])(?P<a>{_TRANS})[,.]?\s+(?P<y>{_YEARX})(?!\s*[.,]?\s*\*)")
TRANS_SHORT = re.compile(rf"(?:(?<=[\s(;.])|^)(?P<a>{_TRANS})\s*,\s*$")
_REF_CUT = re.compile(
    r";|\.\s+(?=(?:See|see|Cf|cf|For|Here|Also|On|Translat\w*|But|Note|Compare|Ibid)\b)|\s+and\s+(?=" + _SURGIVEN + r"[,.]?\s+" + _YEARX + r")")
_PIN_ONLY = re.compile(r"^[.,:\s]*(?:pp?\.?\s*)?(?P<pg>(?:\d+|[ivxlc]+)(?:\s*(?:--?|–)\s*(?:\d+|[ivxlc]+))?(?:\s*,\s*\d+(?:\s*(?:--?|–)\s*\d+)?)*)(?=\s*(?:[.;)]|$))", re.I)


def _pre_author(before: str, pos: int):
    """The author(s) written before a title in the Surname-Given shapes -> dict, or None."""
    for rx in (SG_BEFORE, TRANS_SHORT, SG_NOYEAR):
        m = rx.search(before)
        if m and m.start("a") >= pos:
            a_txt, a_start = m.group("a"), m.start("a")
            lead = re.match(r"([A-Za-z]+\.?)\s+(?=\S)", a_txt)
            while lead and lead.group(1).rstrip(".").lower() in _LEAD_INS and not re.fullmatch(_DASHES, a_txt):
                a_txt, a_start = a_txt[lead.end():], a_start + lead.end()
                lead = re.match(r"([A-Za-z]+\.?)\s+(?=\S)", a_txt)
            return {"m": m, "a": a_txt, "start": a_start, "y": m.groupdict().get("y"), "ry": m.groupdict().get("ry"),
                    "dash": bool(re.fullmatch(_DASHES, a_txt)), "trans": " trans. " in " " + a_txt + " "}
    return None


def _chicago_rest(rest: str, quoted: bool) -> str:
    """What follows a title in the footnote, put into the Chicago author-date shape parse_bib_entry understands."""
    r = re.sub(r"\(Heb\.\)\s*", "", rest).strip(" .,:;")
    r = re.sub(r"^\*[^*]+\*\.?\s*$", "", r) if False else r
    r = re.sub(r"^:\s*\*[^*]+\*\.?\s*", "", r)                                   # a series: ": *Oxford Studies in Late Antiquity.*"
    r = re.sub(r"\bpp?\.\s*", "", r)
    r = re.sub(r"\b([A-ZÀ-Þ][\w\-]+),\s+(?:UK|USA|MA|NY|NJ|CA|PA|CT|IL|OH|MI|MD|D\.C\.)(?=\s*:)", r"\1", r)   # "Richmond, UK: Curzon"
    r = re.sub(r"(\d)\s*(?:–|-)\s*(\d)", r"\1--\2", r)
    if not quoted:
        return (". " + r.strip(" .,") + ".") if r.strip(" .,") else "."
    m = re.match(r"in\s+(?P<eds>.+?)\s*\((?:eds?\.?)\)\s*,\s*\*(?P<b>[^*]+)\*,?\s*(?P<imp>.*)$", r, re.S)
    if m:
        return f'." In *{m.group("b").strip(" ,.")}*, edited by {m.group("eds")}. {m.group("imp").strip(" .,")}.'
    m = re.match(r"(?:in\s+)?\*(?P<b>[^*]+)\*,?\s*(?:(?P<eds>[^,*]+?)\s*\((?:eds?\.?)\)\s*,\s*)?(?P<imp>.*)$", r, re.S)
    if m:
        imp = m.group("imp").strip(" .,")
        if m.group("eds"):
            return f'." In *{m.group("b").strip(" ,.")}*, edited by {m.group("eds")}. {imp}.'
        if re.match(r"\d+\s*[:,(]", imp):                                           # "*Journal*, 21: 1--56"
            return f'." *{m.group("b").strip(" ,.")}* {imp}.'
        return f'." In *{m.group("b").strip(" ,.")}*. {imp}.' if imp else f'." In *{m.group("b").strip(" ,.")}*.'
    return '." ' + r + "."


def _pre_full_text(authors: str, year: str, title: str, quoted: bool, rest: str) -> str:
    title, rest = title.replace("\\'", "'"), rest.replace("\\'", "'")
    title = re.sub(r"^Chapter\s+\d+\s*:\s*", "", title.strip())
    au = authors.rstrip(". ,") + "."
    if quoted:
        return f'{au} {year}. "{title.strip(" ,.")}' + _chicago_rest(rest, True)
    return f"{au} {year}. *{title.strip(' ,.')}*" + _chicago_rest(rest, False)


def _trans_entry(a: str, year: str, orig: str | None, title: str) -> dict:
    """A work cited under its translator ("Halevi trans. Hartwig Hirschfeld 1964. *The Kuzari*"): author = the
    ancient author, translator = the modern one; the year is the edition cited."""
    author, tr = [x.strip() for x in a.split(" trans. ", 1)]
    sur_tr = tr.split()[-1]
    f = {"author": "{" + author + "}", "translator": tr, "title": title.strip(" ,."), "entrytype": "book", "year": year}
    if orig and orig != year:
        f["origdate"] = orig
    return {"key": bibparse.make_citekey([(author, "")], year), "surnames": [author], "alt_surnames": [sur_tr],
            "year": year[:4], "year_raw": year, "fields": f}


class Ref:
    def __init__(self, start, end, authors, title, full_text=None, year=None, pin=None, kind="short",
                 initials=False, surnames=None, parsed=None):
        self.start, self.end, self.authors, self.title = start, end, authors, title
        self.full_text, self.year, self.pin, self.kind, self.initials = full_text, year, pin, kind, initials
        self.parsed = parsed                             # a ready-made entry (translations), instead of parsing full_text
        self.surnames = surnames or _surnames(authors)
        self.et_al = "et al." in authors
        self.entry = None


def _normalize_entry_text(seg: str, is_article: bool) -> str:
    """Footnote reference -> the house bibliography shape parse_bibliography understands."""
    s = seg.strip().rstrip(".")
    s = re.sub(r'^(?:Cf\.|See|see|cf\.|For)\s+', "", s)
    s = re.sub(r'"([^"]+)"', r"'\1'", s)
    s = re.sub(r"^([^,*'\"]+?)\s+in:?\s+(?=\*)", r"\1, ", s)           # "D. Gutas in: *Title* (...)"
    s = re.sub(r"\bin:\s+", "in ", s)
    s = re.sub(r"\((\d{4}[a-z]?)\)", r"\1", s) if is_article else s
    # "*Journal* 46 2013, p. 166-200"  ->  "*Journal* 46, 2013, 166--200"
    s = re.sub(r"(\*[^*]+\*\s+\d+(?:\.\d+)?)\s+((?:1[5-9]|20)\d\d)\b", r"\1, \2", s)
    # "Leipzig, 1820" -> "Leipzig 1820"; the imprint is "Place YYYY" in the house style
    s = re.sub(r"([A-ZÀ-ÖØ-Þ][\w\- ]+?),\s+((?:1[4-9]|20)\d\d(?:\s*(?:--?|–)\s*\d{2,4})?)\s*$", r"\1 \2", s)
    s = re.sub(r",\s*pp?\.\s*", ", ", s)
    s = re.sub(r"(\d)\s*(?:–|-)\s*(\d)", r"\1--\2", s)
    return s + "."


def find_refs(line: str) -> list[Ref]:
    """References inside one footnote line (text after the `[^n]: ` label), left to right."""
    # same-length clean-ups, so the positions found still fit the original line: a soft hyphen inside a name, and
    # escaped quotation marks (\" from Word)
    line = line.replace("\u00ad", " ").replace('\\"', ' "')
    refs: list[Ref] = []
    pos = 0
    prev_authors = None                                # (authors as written, surnames) of the last reference in this line
    for m in TITLE_RE.finditer(line):
        if m.start() < pos:
            continue
        pa = _pre_author(line[:m.start()], pos)
        year_before = None
        sur_over = None
        if pa and pa["dash"]:                          # "------, 2009, ..." = the previous author again
            if not prev_authors:
                continue
            am_start, authors, sur_over = pa["start"], prev_authors[0], prev_authors[1]
            year_before = pa
        elif pa and pa["trans"]:
            am_start, authors = pa["start"], pa["a"].split(" trans. ")[0]
            sur_over = [authors]
            year_before = pa if pa["y"] else {**pa, "y": None}
        elif pa:
            am_start, authors, sur_over = pa["start"], pa["a"], [pa["a"].split(",")[0].strip()]
            year_before = pa if pa["y"] else None      # MLA "Surname, Given. "Title" ...": the year comes after the title
        else:
            am = AUTHORS_END.search(line[:m.start()])
            if not am or am.start("a") < pos:
                continue
            am_start, authors = am.start("a"), am.group("a")
        if sur_over is None and year_before is None:
            pass
        has_init = bool(re.match(_INIT, authors)) or bool(pa and not pa["trans"])
        if year_before is not None and year_before["y"]:
            # ---- Surname, Given, YEAR, Title ... / Author trans. Translator YEAR. *Title* ... ----
            qtext = m.group("q") or m.group("sq")
            title = (m.group("it") or qtext).strip()
            if m.group("q") and not re.match(rf"[{_CAP}Ͱ-Ͽ]", title.lstrip("*'‘\"")):
                continue
            tail = line[m.end():]
            year = year_before["ry"] or year_before["y"]
            pm = _PIN_ONLY.match(tail)
            if pa["trans"] and not pm:                                 # "pp. 274, referencing *Pirkei Avot*": the pages only
                pm = re.match(r"^[.,:\s]*(?:pp?\.?\s*)?(?P<pg>\d+(?:\s*(?:--?|–)\s*\d+)?)(?![\w])", tail)
            cm = _REF_CUT.search(tail)
            cut = cm.start() if cm else len(tail)
            if pm and (pa["trans"] or pm.end() <= cut + 1):
                rest, pin, end = "", _fix_pages(pm.group("pg")), m.end() + pm.end("pg")
            else:
                rest = tail[:cut]
                pin = None
                tp = re.search(r",?\s*pp?\.\s*(?P<pg>\d+(?:\s*(?:--?|–)\s*\d+)?(?:\s*,\s*\d+(?:\s*(?:--?|–)\s*\d+)?)*)\s*\.?\s*$", rest)
                if tp and (("," in tp.group("pg")) or ":" not in rest[:tp.start()]):      # a list of pages, or no imprint: cited pages
                    pin = _fix_pages(tp.group("pg"))
                    rest = rest[:tp.start()]
                end = m.end() + (cut if not tp or pin is None else tp.end() + 0) if False else m.end() + cut
                end = m.end() + cut
            end = max(end, m.end())
            quoted = qtext is not None
            if pa["trans"]:
                tr_a = pa["a"] if not pa["dash"] else None
                parsed = _trans_entry(tr_a, year, year_before["y"] if year_before["ry"] else None, re.sub(r"\*", "", title))
                ref = Ref(am_start, end, authors, title.strip(" ,."), year=year, pin=pin, kind="full", initials=False,
                          surnames=sur_over, parsed=parsed)
            else:
                ref = Ref(am_start, end, authors, title.strip(" ,."), full_text=_pre_full_text(authors, year, title, quoted, rest),
                          year=year, pin=pin, kind="full", initials=True, surnames=sur_over)
            refs.append(ref)
            prev_authors = (authors, sur_over)
            pos = end
            continue
        qtext = m.group("q") or m.group("sq")
        title = (m.group("it") or qtext).strip()
        if m.group("q") and not re.match(rf"[{_CAP}Ͱ-Ͽ]", title.lstrip("*'‘\"")):
            continue                                   # a quotation starting lowercase
        is_quoted = qtext is not None
        tail = line[m.end():]
        # a year before any sentence break => a full reference
        masked = re.sub(r"\*[^*\n]+\*", lambda mm: " " * len(mm.group(0)), tail[:300])   # a year inside an italic title is not the date
        ym = YEAR_RE.search(masked)
        full = False
        if ym:
            gap = tail[:ym.start()]
            brk = [w for w in re.findall(r"([a-zà-ÿ]{2,})\.\s+[A-ZÀ-ÖØ-Þ]", masked[:ym.start()]) if w.lower() not in ABBR_OK]
            full = not brk and not re.search(r";\s", masked[:ym.start()]) and ('"' not in gap.replace('"', '', 0) or True) and not re.search(r'[:;]\s*["“]', gap)
        if full:
            end = m.end() + ym.end()
            if tail[ym.end():ym.end() + 1] == ")":
                end += 1
            else:                                      # "(Basel: Henricus Petri, 1573; repr. Olms, 1969 and 2005)"
                rm = re.match(r";\s*(?:repr|rpt|reprint|rev|2nd|3rd)\b[^()\n]*\)", tail[ym.end():])
                if rm:
                    end += rm.end()
            rest = line[end:]
            pin = None
            extent = False
            article = is_quoted or bool(re.search(r"\bin:?\s+[A-Z]", tail[:ym.start()])) or \
                bool(re.search(r"\*\s+\d+\s*\(?$", tail[:ym.start()].rstrip()))
            lm = LOCATOR.match(rest)
            ent_end = end
            if lm:
                if article and re.search(r"--?|–", lm.group("pg")):
                    ent_end = end + lm.end("pg")         # an article/chapter's own page range
                    extent = True
                    # "7-168: 133-152": the chapter's extent, then the pages cited
                    pm = re.match(r"\s*:\s*(?P<pg>\d+(?:\s*(?:--?|–)\s*\d+)?)\b(?!\s*[:\w])", rest[lm.end("pg"):])
                    if pm:
                        pin = _fix_pages(pm.group("pg"))
                        ent_end += pm.end()
                else:
                    pin = _fix_pages(lm.group("pg"))
                    ent_end = end + lm.end("pg")
            seg_start = am_start
            seg = line[seg_start:end] + (rest[:lm.end("pg")] if lm and (pin is None or extent) else "")
            ft = _normalize_entry_text(seg, article)
            if pa and pa["y"] is None and not pa["trans"] and not pa["dash"]:        # MLA: "Surname, Given. "Title". *Book*, Place: Publisher, 2020"
                ft = _pre_full_text(authors, ym.group(1), title, is_quoted, tail[:ym.start()].rstrip(" ,"))
            ref = Ref(seg_start, ent_end, authors, title, full_text=ft,
                      year=ym.group(1), pin=pin, kind="full", initials=has_init, surnames=sur_over)
            prev_authors = (authors, sur_over)
            refs.append(ref)
            pos = ent_end
            continue
        # short reference: author, *Title*, locator
        lm = LOCATOR.match(tail)
        end = m.end() + (lm.end("pg") if lm else 0)
        if qtext and not m.group("sq") and not lm and not re.match(r",?\s+in\s+\*", tail):
            continue                                   # a bare quoted phrase, not a cited title
        ref = Ref(am_start, end, authors, title, pin=_fix_pages(lm.group("pg")) if lm else None,
                  kind="short", initials=has_init, surnames=sur_over)
        prev_authors = (authors, sur_over)
        refs.append(ref)
        pos = end
    # a translation cited by translator and year, without a title: "Halevi trans. Hirschfeld 1964, pp. 37-38"
    for ym in TRANS_YEAR.finditer(line):
        if any(r.start <= ym.start() < r.end for r in refs):
            continue
        lm = LOCATOR.match(line[ym.end():])
        end = ym.end() + (lm.end("pg") if lm else 0)
        refs.append(Ref(ym.start(), end, ym.group("a").split(" trans. ")[0], "", year=ym.group("y")[:4], kind="short",
                        pin=_fix_pages(lm.group("pg")) if lm else None, surnames=[ym.group("a").split(" trans. ")[0]]))
    refs.sort(key=lambda r: r.start)
    return refs


# ------------------------------------------------------------------------
# resolving
# ------------------------------------------------------------------------

class Context:
    def __init__(self, master_rows, volume_keys, text: str, typed=None):
        self.rows = master_rows                      # load_bib_index rows (entry, author_lower, year)
        self.volume_keys = volume_keys
        self.chapter: list[dict] = []                # parsed full references of this chapter
        self.modern: set[str] = set()
        for r in master_rows:
            for a in re.split(r"\s+and\s+", r["author_lower"]):
                self.modern.add(bibparse.surname_core(a.split(",")[0]).lower() if hasattr(bibparse, "surname_core") else a.split(",")[0].strip().lower())
        used = {r["entry"].key for r in master_rows} | set(volume_keys)
        for line in re.findall(r"^\[\^\d+\]: (.*)$", text, re.M):
            for r in find_refs(line):
                if r.kind != "full":
                    continue
                e = dict(r.parsed) if r.parsed else bibparse.parse_bib_entry(r.full_text)
                if not e:
                    continue
                bs = e["fields"].get("booksubtitle", "")           # "Brighton: Academic Studies Press, 237--319" is the imprint, not a subtitle
                if bs and e["fields"].get("publisher") and e["fields"]["publisher"].split()[0] in bs:
                    e["fields"].pop("booksubtitle")
                dup = next((c for c in self.chapter
                            if c["surnames"] == e["surnames"] and c["year"] == e["year"]
                            and title_score(r.title, c["_title"]) >= 0.8), None)
                if dup:
                    continue
                e["_title"] = r.title
                key = e["key"]
                k = key
                n = 0
                while k in used:
                    n += 1
                    k = key + "abcdefghijklmnopqrstuvwxyz"[min(n - 1, 25)]
                e["key"] = k
                used.add(k)
                self.chapter.append(e)
                self.modern.update(s.lower() for s in e["surnames"])
        self.typed = list(typed or [])               # parsed entries of the chapter's own typed bibliography
        self.modern.update(s.lower() for e in self.typed for s in e["surnames"]       # not "{Origen}" & co.
                           if "," in (e["fields"].get("author") or e["fields"].get("editor") or ""))
        self.by_ref: dict = {}


def _match_master(ctx: Context, r: Ref):
    best, best_s = [], 0.0
    for row in ctx.rows:
        if r.year and row["year"] != r.year[:4]:
            continue
        if r.et_al and len(re.split(r"\s+and\s+", row["author_lower"])) < 2:
            continue
        if not all(bibparse.surname_in(s, row["author_lower"]) for s in r.surnames):
            continue
        t = row["entry"].fields_dict.get("title")
        sub = row["entry"].fields_dict.get("subtitle")
        full_title = (t.value if t else "") + " " + (sub.value if sub else "")
        if getattr(r, "kind", "") == "short":
            st = row["entry"].fields_dict.get("shorttitle")
            if not _covers(r.title, full_title + " " + (st.value if st else "")):
                continue
        score = title_score(r.title, full_title)
        if score > best_s + 1e-9:
            best, best_s = [row["entry"]], score
        elif abs(score - best_s) < 1e-9 and score > 0:
            best.append(row["entry"])
    if best_s >= 0.75 and len(best) >= 1:
        pref = [e for e in best if e.key in ctx.volume_keys]
        return (pref or best)[0]
    return None


def _covers(cited: str, entry_title: str) -> bool:
    """Every significant word of a SHORT title occurs in the entry's title. Three words out of four is not
    enough: "Classical Arabic Wisdom Literature" is not "Greek Wisdom Literature in Arabic Translation"."""
    a = _words(cited)[:8]
    return bool(a) and set(a) <= set(_words(entry_title))


class _TwinRef:
    def __init__(self, e: dict):
        f = e["fields"]
        self.surnames, self.year, self.et_al = list(e["surnames"]), e.get("year", ""), False
        self.title = re.sub(r"\*", "", f.get("title", "") + (": " + f["subtitle"] if f.get("subtitle") else ""))


def _master_twin(ctx: Context, typed_entry: dict):
    """A typed-bibliography entry that already exists in the master bib or volume.bib (same author(s), year, title)."""
    if not typed_entry.get("year") or not typed_entry["fields"].get("title"):
        return None
    return _match_master(ctx, _TwinRef(typed_entry))


def _match_chapter(ctx: Context, r: Ref):
    t = _match_typed(ctx, r) if ctx.typed else None
    if t is not None:
        return t
    cands = []
    for e in ctx.chapter:
        if not all(any(s.lower() == x.lower() or bibparse.surname_core(s).lower() == bibparse.surname_core(x).lower()
                       for x in e["surnames"] + e.get("alt_surnames", [])) for s in r.surnames):
            continue
        if r.year and e["year"] != r.year[:4]:
            continue
        whole = e["_title"] + " " + e["fields"].get("title", "") + " " + e["fields"].get("subtitle", "")
        if not r.title or (title_score(r.title, e["_title"]) >= 0.75 and (r.kind != "short" or _covers(r.title, whole))):
            cands.append(e)
    return cands[0] if len(cands) >= 1 else None


def _typed_names(e: dict) -> list[str]:
    """Surnames of a typed-bibliography entry: its authors plus any editors/translators."""
    f = e["fields"]
    out = list(e["surnames"])
    for role in ("editor", "translator"):
        for n in re.split(r"\s+and\s+", f.get(role, "")):
            n = n.strip(" {}.")
            n = n.split(",")[0].strip() if "," in n else n.rsplit(" ", 1)[-1]       # "Henry Chadwick" or "Chadwick, Henry"
            if n:
                out.append(n)
    return out


def _match_typed(ctx: Context, r: Ref):
    """A reference (full or short) that points at an entry of the chapter's own typed bibliography:
    same surname (author, editor or translator), same year if the note gives one, similar title or series.
    Two plausible entries (two editions of one work) are told apart by a following "(trans. X, 16)"."""
    cands = []
    for e in ctx.typed:
        names = [_fold(bibparse.surname_core(x)) for x in _typed_names(e)]
        # "Pico" / "Mirandola" both point at the typed surname "Pico della Mirandola"
        parts = {w for n in names for w in n.split()}
        if not all(_fold(bibparse.surname_core(x)) in names or _fold(bibparse.surname_core(x)) in parts for x in r.surnames):
            continue
        if r.year and e["year"] and e["year"] != r.year[:4]:
            continue
        f = e["fields"]
        text = " ".join(f.get(k, "") for k in ("title", "series", "diag")).replace("*", "")
        whole = text + " " + f.get("subtitle", "")
        if title_score(r.title, text) >= 0.75 and (r.kind != "short" or _covers(r.title, whole)):
            cands.append(e)
    if len(cands) > 1 and r.kind == "short":
        # "Alon, *Socrates*" is Alon's own book, not "Berman and Alon, 'Socrates on Law ...'"
        own = [e for e in cands if len(e["surnames"]) == len(r.surnames)]
        cands = own or cands
        # "Wakelnig, 'Al-ʿĀmirī'" is the entry titled so, not "Metaphysics in al-ʿĀmirī"
        w = _words(r.title)
        lead = [e for e in cands if _words(e["fields"].get("title", ""))[: len(w)] == w]
        cands = lead or cands
    if len(cands) > 1:
        m = re.search(r"\((?:trans|ed)\.\s+(?:[A-Z]\.\s*)*(?P<n>[A-ZÀ-Þ][\w\-]+)", getattr(ctx, "tail", "")[:80])
        if m:
            pick = [e for e in cands if m.group("n").lower() in
                    (bibparse.surname_core(x).lower() for x in _typed_names(e)[len(e["surnames"]):])]
            cands = pick if len(pick) == 1 else []
        else:
            cands = []                                 # ambiguous: leave it for the human
    return cands[0] if cands else None



def _fold(x: str) -> str:
    """'Al-ʿĀmirī' / 'ʿĀmirī' -> 'amiri' (no diacritics, no ʿ/ʾ, no leading al-)."""
    x = unicodedata.normalize("NFKD", x.lower())
    x = "".join(c for c in x if not unicodedata.combining(c))
    x = re.sub(r"[ʿʾʼ’'`\-]", " ", x).strip()
    x = re.sub(r"^(?:al|el)\s+", "", x)
    return re.sub(r"\s+", " ", x)


_GIVEN_PARTICLES = {"le", "la", "de", "van", "von", "der", "den", "del", "della", "di", "du", "des", "dos", "al", "el"}


# words that can stand right before a full reference without being a first name
_LEAD_INS = {"see", "cf", "compare", "also", "and", "for", "on", "in", "by", "contra", "pace", "with", "from", "as", "after",
             "against", "following", "thus", "further", "similarly", "likewise", "recently", "later", "earlier", "especially",
             "notably", "review", "reviewed", "edition", "edited", "translated", "contrast", "but", "or", "the", "this", "these",
             "his", "her", "their", "its", "e.g", "i.e", "viz", "ibid", "idem", "cit", "op", "art", "vol", "ed", "eds", "trans",
             "among", "other", "others", "mainly", "mostly", "namely", "partly", "now", "then", "here", "there", "note",
             "notes", "article", "chapter", "book", "study", "studies", "edition", "text", "translation"}


def _extend_given(body: str, start: int, parsed: dict, kind: str = "full") -> int:
    """'Vito [@limone2018]' / 'A. Le [@leboulluec1985]': a match on the surname alone leaves the first name,
    initials or particle in front of it; pull them into the citation when they belong to the entry's author."""
    f = parsed["fields"]
    own = {w.lower() for w in re.findall(r"[^\W\d_]+", " ".join(
        (f.get(k) or "") for k in ("author", "editor")))} - {"and", "et", "al"}
    # a footnote reference only gives the surname ("Hans Daiber, *Title* (...)" is captured as "Daiber"): before a FULL
    # reference, up to two capitalised words that are not lead-ins ("See", "Cf.", "On"...) are the first names
    main = f.get("author") or f.get("editor") or ""
    given = main.split(",", 1)[1] if "," in main else ""
    bare_author = (kind == "full" and " and " not in main
                   and all(len(w.rstrip(".")) <= 2 for w in re.findall(r"[^\W\d_]+\.?", given)))
    extra = 0
    while True:
        m = re.search(r"(?:^|(?<=[\s(;,]))([^\W\d_][\w\-'.]*)\s+$", body[:start])
        if not m:
            return start
        w = m.group(1)
        bare = w.rstrip(".").lower()
        name_like = (bare_author and extra < 2 and w[0].isupper() and w.rstrip(".").isalpha() and len(bare) > 2
                     and bare not in _LEAD_INS and not bare.endswith("ly") and bare not in _GIVEN_PARTICLES)
        arab = bare_author and (bool(re.match(r"^(?:(?:al|el)-\w|[ʿʾ]\w)", w)) or bare in ("ibn", "bin"))
        if re.fullmatch(r"(?:[A-ZÀ-Þ]\.?-?)+", w) or bare in own or bare in _GIVEN_PARTICLES and w[0].isupper() or name_like or arab:
            if name_like and re.search(r"(?:\band|&)\s+$", body[:m.start(1)]):
                return start                      # "Aileen Das and Pauline Koetschet": several authors, leave it
            if name_like and bare not in own:
                extra += 1
            start = m.start(1)
        else:
            return start


def process_line(line: str, ctx: Context, auto_cls, flag_unresolved: bool):
    """-> (new_line, resolved entries, unresolved [(text, reason)]). `line` is a whole `[^n]: ...` line."""
    m = re.match(r"(\[\^\d+\]:\s*)(.*)$", line)
    if not m:
        return line, [], []
    head, body = m.groups()
    refs = find_refs(body)
    resolved, unresolved = [], []
    for r in reversed(refs):
        entry = None
        typed_parsed = None
        ctx.tail = body[r.end:r.end + 100]
        if r.kind == "full":
            entry = _match_master(ctx, r)
            if entry is None:
                c = _match_chapter(ctx, r)
                if c is not None:
                    entry = auto_cls(c)
        else:
            entry = _match_chapter(ctx, r)
            if entry is not None:
                # the same work may already be in the master bib / volume.bib under its own key: use that
                typed_parsed = entry.get("fields") and entry
                entry = _master_twin(ctx, entry) or auto_cls(entry)
            else:
                entry = _match_master(ctx, r)
        if entry is None:
            modern = r.initials or any(s.lower() in ctx.modern for s in r.surnames)
            if modern and r.kind == "short":
                txt = body[r.start:r.end]
                unresolved.append((txt, "no matching reference (short title) -- no full reference in this "
                                        "chapter's footnotes or in the bib"))
                if flag_unresolved:
                    body = body[:r.start] + f"=={txt}==" + body[r.end:]
            elif modern and r.kind == "full":
                txt = body[r.start:r.end]
                unresolved.append((txt, "full reference could not be parsed into an entry"))
                if flag_unresolved:
                    body = body[:r.start] + f"=={txt}==" + body[r.end:]
            continue
        resolved.append(entry)
        cite = f"[@{entry.key}, {r.pin}]" if r.pin else f"[@{entry.key}]"
        start = r.start
        if getattr(entry, "_parsed", None):
            start = _extend_given(body, start, entry._parsed, r.kind)
        elif typed_parsed:
            start = _extend_given(body, start, typed_parsed, r.kind)
        end = r.end
        if r.kind == "short" and not r.pin:
            tm = re.match(r",?\s+in\s+\*[^*]+\*(?:,\s*(?:eds?\.)\s+[^()*;\n]+?(?=\s*\())?(?:\s*\([^()\n]*\))?"
                          r"(?:,\s*(?:[IVX]+,\s*)?\d+(?:\s*(?:--?|–)\s*\d+)?)?", body[end:])
            if tm:
                end += tm.end()
        while start > 0 and body[start - 1] == "\u00ad":
            start -= 1
        body = body[:start] + cite + body[end:]
    return head + body, resolved, unresolved


# An imprint ("*Title*, Leiden, 1655") looks like "Author Year" to link_citations' other pass: hide it.
IMPRINT_RE = re.compile(r"(?:(?<=, )|(?<=\*, )|(?<=\())(?P<place>[A-ZÀ-ÖØ-Þ][\w\-]+(?:\s[A-ZÀ-ÖØ-Þ][\w\-]+)?),\s+(?P<yr>(?:1[4-9]|20)\d\d(?:\s*(?:--?|–)\s*\d{2,4})?)")


def hide_imprints(line: str, modern=frozenset()):
    saved = []
    def sub(m):
        if m.group("place").lower() in modern:        # a real surname ("..., Varga, 2013"): leave it
            return m.group(0)
        saved.append(m.group(0))
        return f"\ue000{len(saved) - 1}\ue001"
    return IMPRINT_RE.sub(sub, line), saved


def restore_imprints(line: str, saved) -> str:
    return re.sub("\ue000(\\d+)\ue001", lambda m: saved[int(m.group(1))], line)
