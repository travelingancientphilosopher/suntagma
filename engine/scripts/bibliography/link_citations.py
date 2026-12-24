#!/usr/bin/env python3
"""
Match "Author Year[, pages]" citations in a chapter's footnotes against a
master BibLaTeX/Zotero library (e.g. an export of your Zotero library
with Better BibTeX), replacing confident matches with pandoc's
`[@citekey, pages]` citation syntax and copying the matched bib entries
into bib/volume.bib so the shared bibliography stays self-contained (no
build-time dependency on your personal library file).

    python3 scripts/bibliography/link_citations.py \\
        --md chapters/16-gourinat-19th-century-philologists.md \\
        --master-bib ~/Zotero/my-library.bib

Always a dry run first: prints a report of what WOULD change (resolved
citations, and unresolved ones needing attention) without touching any
file. Add --apply to actually rewrite the chapter and update
bib/volume.bib.

Matching is heuristic -- "Hollis and Brandsma 2020, 29" is split into
surnames {Hollis, Brandsma} + year 2020, matched against master-bib
entries whose author field contains every one of those surnames and
whose year matches. If that's ambiguous (zero or multiple candidate
entries) the citation is left as plain text; with --apply, it's also
wrapped in an `.editorial` flag so it shows up as a Word comment in the
next `chapter-docx-internal` build instead of silently staying
unresolved -- see the "not everything will resolve" note in the
printed report.

--parse-unmatched: for anything with no match in --master-bib, also try
the chapter's OWN typed bibliography (a "**Bibliographical references**"
/ "Bibliography" / "References" section, as most authors' original
submissions have) via scripts/bibliography/parse_bibliography.py. This is a heuristic
reference-list parser, not a real one -- it drafts a BibTeX entry from
the typed reference and resolves the citation to it, but every entry it
produces carries a `note = {AUTO-GENERATED from typed bibliography --
verify. ...}` field, and anything it can't confidently classify comes
out as @misc with the raw tail text preserved in that note instead of
guessed fields. Treat these as drafts: check them against the original
before trusting the volume bibliography. Off by default -- pass it
explicitly.

Known limitations (check the dry-run report rather than trusting a
silent success):
  - main-text citations are handled only in the two standard forms, "(Ross 1924, 2.420--1)"
    -> [@ross1924, 2.420--1] and "Ross (1924, 2.420--1)" -> Ross [-@ross1924, 2.420--1];
    a bare "(1994, 243)" after a name mentioned earlier is only reported (--no-body: footnotes only)
  - doesn't handle elliptical citations that drop a repeated author,
    e.g. "Hollis and Brandsma 2020 and 2023" (matches "...2020" only)
  - primary-source references (Damascius, Proclus, Plato by title/line)
    are not citations in this sense and are correctly never matched
  - --parse-unmatched covers the common author-year humanities patterns
    (book / article / edited-volume chapter) seen in this volume so far;
    unusual reference formats fall through to a flagged @misc draft
    rather than a wrong guess
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import datetime
import re
from pathlib import Path

import bibtexparser

import parse_bibliography as bibparse

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BIB as VOLUME_BIB

FOOTNOTE_LINE_RE = re.compile(r"^\[\^[^\]\s]+\]:.*$", re.MULTILINE)   # any label: numeric, [^newN] from imports, or hand-named

# Matches exactly the .editorial flag this script itself wraps an
# unresolved citation in (see process_footnote_line below) -- author is
# always "pipeline" and the note always starts with this fixed phrase,
# which is never used for a hand-written editorial comment, so this can't
# accidentally unwrap something one of the editors wrote. Used to make
# re-running the script on the same file idempotent: without this, the
# raw "Author Year" text is still sitting inside the wrapped span, so a
# second run's CITATION_RE match finds it again and wraps ANOTHER layer
# of .editorial around the first, and a third run nests a third layer,
# and so on -- each layer's identical note then shows up concatenated in
# the Word comment (comments.lua joins every note found in a footnote
# with " | "), which is what produced the repeated message. Unwrapping
# these back to plain text before matching keeps one citation -> at most
# one flag, no matter how many times the script runs.
PIPELINE_FLAG_RE = re.compile(
    r'\[(?P<inner>[^\[\]]*)\]\{\.editorial author="pipeline" date="[^"]*" '
    r'note="citation not auto-linked \([^"]*\) -- add \[@citekey\] by hand"\}'
)


# The report this script leaves at the top of a chapter on --apply: an internal
# "REVIEW at top" block listing citations it could not link. Its author name is the
# marker used to find (and replace) it on the next run.
REPORT_AUTHOR = "link-citations"
REPORT_BLOCK_RE = re.compile(
    r"<!--\s*REVIEW at top\s*\n- \*\*" + re.escape(REPORT_AUTHOR) + r"\*\*.*?-->[ \t]*\n*", re.S)
REPORT_ITEM_RE = re.compile(r"^\s+- (?P<cite>.+?) --- ", re.M)


def unwrap_previous_report(text: str) -> str:
    """Remove the report block from an earlier run and take the ==highlight==
    off the citations it listed, so this run starts from plain text again."""
    m = REPORT_BLOCK_RE.search(text)
    if not m:
        return text
    for it in REPORT_ITEM_RE.finditer(m.group(0)):
        cite = it.group("cite")
        text = text.replace(f"=={cite}==", cite)
    return REPORT_BLOCK_RE.sub("", text, count=1)


def write_report(text: str, unresolved: list[tuple[str, str]]) -> str:
    """Put the unresolved list in a REVIEW-at-top block right after the YAML
    frontmatter (replacing any earlier one)."""
    items = sorted(set(unresolved))
    if not items:
        return text
    today = datetime.date.today().isoformat()
    lines = [f"<!-- REVIEW at top",
             f"- **{REPORT_AUTHOR}** ({today}): {len(items)} citation(s) could not be linked to a "
             "bibliography entry. Text citations are ==highlighted== in the footnotes; fix, then rerun "
             "`make link-citations` (this note is rebuilt each run)."]
    for cite, reason in items:
        lines.append(f"  - {cite} --- {reason}")
    lines.append("-->")
    block = "\n".join(lines) + "\n\n"
    fm = re.match(r"\A---\n.*?\n---\n\n?", text, re.S)
    pos = fm.end() if fm else 0
    return text[:pos] + block + text[pos:]


def unwrap_pipeline_flags(text: str) -> str:
    """Strip this script's own .editorial flags back to their plain
    citation text, repeatedly, so any pre-existing nesting from earlier
    runs collapses back to a single layer before re-matching. Safe to
    call unconditionally -- a file with no such flags is returned
    unchanged."""
    prev = None
    while prev != text:
        prev = text
        text = PIPELINE_FLAG_RE.sub(lambda m: m.group("inner"), text)
    return text

# "Author[ and Author2] Year[, pages]" -- see module docstring for what
# this does and doesn't catch. A page token is arabic digits OR lowercase
# roman numerals (front-matter pagination, common in the older editions
# this volume cites, e.g. "Arnim 1905, v." for a preface page) -- without
# the roman alternative, a roman-numeral page silently failed to match
# and was left dangling as plain text right after the converted citation.
CITATION_RE = re.compile(
    r"""
    (?P<authors>
        (?:(?:[Dd]e|[Vv]an|[Vv]on|[Dd]er|[Dd]en|[Dd]es|[Dd]el|[Dd]ella|[Dd]i|[Dd]u|[Dd]os|[Ll]a|[Ll]e|[Tt]en|[Tt]er|Al|El|Ibn)\s+)*   # particles ("De Wilde", "Van der Linde", "Des Marais")
        [^\W\d_a-z][\w'’.-]*                    # first surname (capital, incl. non-ASCII: Ṣ, Ṯ, Ā ...)
        (?:(?:,\s+(?:(?:[Dd]e|[Vv]an|[Vv]on|[Dd]er|[Dd]en|[Dd]es|[Dd]el|[Dd]ella|[Dd]i|[Dd]u|[Dd]os|[Ll]a|[Ll]e|[Tt]en|[Tt]er)\s+)*[^\W\d_a-z][\w'’.-]*)+   # "A, B, & C"
           ,?\s+(?:and|&)\s+(?:(?:[Dd]e|[Vv]an|[Vv]on|[Dd]er|[Dd]en|[Dd]es|[Dd]el|[Dd]ella|[Dd]i|[Dd]u|[Dd]os|[Ll]a|[Ll]e|[Tt]en|[Tt]er)\s+)*[^\W\d_a-z][\w'’.-]*
          |\s+et\s+al\.?                          # "Allen et al." (3+ authors)
          |\s+(?:and|&)\s+(?:(?:[Dd]e|[Vv]an|[Vv]on|[Dd]er|[Dd]en|[Dd]es|[Dd]el|[Dd]ella|[Dd]i|[Dd]u|[Dd]os|[Ll]a|[Ll]e|[Tt]en|[Tt]er)\s+)*[^\W\d_a-z][\w'’.-]*  # optional second surname
          |\s+al-[^\W\d_][\w'’ʾʿ-]*)?           # or a patronymic/corporate "al-X" tail (Ikhwān al-Ṣafāʾ)
    )
    ,?\s+(?P<open>\()?                           # "Hensley (1994)": narrative form, year in parentheses
    (?P<year>\d{4}(?!\d)[a-z]?)                  # not the start of a longer number ("Add. 23365")
    (?P<yextra>\s?(?:--|–)\s?\d{2,4}(?!\d)               # year range: "Zeller 1844--1852"
        |\s\\?\[\d{4}\\?\]                             # original date: "Lindner 1967 [1936]"
    )?
    (?(open)\))                                # close the parenthesis opened before the year
    (?:(?:[,:]\s*|(?<=\))\s+)(?:pp?\.\s*)?(?P<pages>         # pages after a comma OR a colon ("Valenti 1990a: 59"), or after "(2001) 296-342"
        (?:[IVXLC]+,\s*)?                      # optional volume, e.g. "1957, I, 375.12"
        (?:[0-9]+(?:\.[0-9]+)?|[ivxlcdm]+(?![a-z]))
        (?:\s?(?:-{1,3}|[–—])\s?(?:[0-9]+(?:\.[0-9]+)?|[ivxlcdm]+(?![a-z])))?
        (?:,\s*(?:[0-9]+(?:\.[0-9]+)?|[ivxlcdm]+(?![a-z]))(?:\s?(?:-{1,3}|[–—])\s?(?:[0-9]+(?:\.[0-9]+)?|[ivxlcdm]+(?![a-z])))?)*
    ))?
    """,
    re.VERBOSE,
)


def is_et_al(authors: str) -> bool:
    return bool(re.search(r"\bet\s+al\.?$", authors.strip()))


def split_surnames(authors: str) -> list[str]:
    authors = re.sub(r"\s+et\s+al\.?$", "", authors.strip())
    parts = re.split(r",\s*(?:(?:and|&)\s+)?|\s+(?:and|&)\s+", authors)
    return [p.strip() for p in parts if p.strip()]


def load_bib_index(path: Path):
    lib = bibtexparser.parse_file(str(path))
    index = []
    for entry in lib.entries:
        fields = entry.fields_dict
        # edited volumes / handbooks are cited by their editors ("Kondo and
        # Hoshino, 2025"), so an editor-only entry is indexed by editor
        author = fields.get("author") or fields.get("editor")
        # Better BibTeX / biblatex exports often carry `date = {1990-05-01}`
        # instead of `year`
        year = fields.get("year") or fields.get("date")
        if not author or not year:
            continue
        author_val = author.value
        # an ancient author ({{Josephus}}) is cited by the modern editor/translator ("Reinach 1930")
        if author_val.lstrip().startswith("{"):
            author_val += " " + " ".join(fields[k].value for k in ("editor", "translator") if k in fields)
        year_val = re.sub(r"[^0-9]", "", year.value)[:4]
        index.append({"entry": entry, "author_lower": author_val.lower(), "year": year_val})
    return index


def load_bib_by_key(path: Path) -> dict:
    """key -> entry, for every entry in a .bib file -- unlike
    load_bib_index (which is for the "Author Year" text-matching flow
    and skips anything missing an author/year field), this is a plain
    lookup by the BibLaTeX key itself, since an already-present [@key]
    citation names its entry directly and needs no author/year
    heuristic to resolve."""
    lib = bibtexparser.parse_file(str(path))
    return {entry.key: entry for entry in lib.entries}


# An already-linked pandoc citation: [@key], [@key, pages], or several
# in one bracket ([@key1; @key2, 12-14]). Deliberately excludes the
# literal key "citekey" -- this script's own unresolved-citation flag
# text contains the literal string "[@citekey]" as an instruction
# ("...add [@citekey] by hand"), which would otherwise look exactly
# like a real citation to match against.
EXISTING_KEY_RE = re.compile(r"(?<![\w.\\])@([A-Za-z][\w:.#$%&\-+?<>~/]*)")


# Keys already in bib/volume.bib (set in main()). When an "Author Year"
# citation matches several bib entries (two Lorenz 2022s, two editions of
# Pryce 2013 ...), the one the volume already uses wins -- but only if
# that leaves exactly one candidate; otherwise it stays ambiguous.
PREFERRED_KEYS: set[str] = set()


def find_candidates(surnames: list[str], year: str, index, et_al: bool = False) -> list:
    out, seen = [], set()
    for row in index:
        if row["year"] != year[:4]:
            continue
        # "Allen et al." only fits an entry with more than one author/editor
        if et_al and len(re.split(r"\s+and\s+", row["author_lower"])) < 2:
            continue
        if all(bibparse.surname_in(s, row["author_lower"]) for s in surnames):
            if row["entry"].key not in seen:  # same key in master and volume.bib
                seen.add(row["entry"].key)
                out.append(row["entry"])
    if len(out) > 1:
        preferred = [e for e in out if e.key in PREFERRED_KEYS]
        if len(preferred) == 1:
            return preferred
    return out


def serialize_entry(entry) -> str:
    lines = [f"@{entry.entry_type}{{{entry.key},"]
    for field in entry.fields:
        lines.append(f"  {field.key} = {{{field.value}}},")
    lines.append("}")
    return "\n".join(lines)


def existing_keys(path: Path) -> set[str]:
    if not path.exists():
        return set()
    lib = bibtexparser.parse_file(str(path))
    return {e.key for e in lib.entries}


class AutoParsedEntry:
    """Minimal stand-in with the same .key attribute serialize_entry's
    caller relies on, so resolved master-bib entries and auto-parsed
    draft entries can flow through the same resolved_entries list."""

    def __init__(self, parsed: dict):
        self.key = parsed["key"]
        self._parsed = parsed

    def to_bibtex(self) -> str:
        return bibparse.entry_to_bibtex(self._parsed)


# Months, abbreviated states and imprint words that stand in front of a year without being an author.
NOT_SURNAMES_BEFORE_YEAR = {
    "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept", "Oct", "Nov", "Dec", "January", "February", "March",
    "April", "June", "July", "August", "September", "October", "November", "December",
    "Ill", "Mass", "Conn", "Calif", "Penn", "Reprint", "Repr", "Rpt", "Aldershot", "Brighton", "Burlington", "Farnham",
}


# Words that start a sentence before a year ("In 1805 ...") and are never surnames.
NON_AUTHOR_WORDS = {
    "Add", "Adds", "Ms", "Mss", "Cod", "Codex", "Fol", "Ff",
    "In", "On", "At", "By", "After", "Before", "Since", "During", "Until", "From", "To",
    "Of", "For", "With", "Between", "Around", "Through", "Under", "Over", "About", "Circa",
    "By", "Within", "Throughout", "Early", "Late", "Mid",
}

# "Zeller 1844--1852" / "Lindner 1967 [1936]": the extra year text is dropped when the
# citation becomes [@key]; collected here so the report can say so.
YEAR_EXTRA_NOTES: list[str] = []


def note_year_extra(m):
    if m.group("yextra"):
        YEAR_EXTRA_NOTES.append(m.group(0))


# (citation text, master-bib key rejected, typed-bibliography key used) -- reported at the end
TITLE_MISMATCHES: set[tuple[str, str, str]] = set()
_TITLE_STOP = {"the", "and", "of", "in", "on", "to", "a", "an", "de", "der", "die", "das", "und", "et", "la", "le",
               "les", "du", "des", "del", "di", "il", "for", "from", "with", "its", "his", "their"}


def _title_words(s: str) -> set[str]:
    s = re.sub(r"\\[a-zA-Z]+|[{}$]", "", s.lower())
    return {w for w in re.findall(r"[^\W\d_]{4,}", s) if w not in _TITLE_STOP}


def titles_compatible(master_entry, typed: dict) -> bool:
    """Do the master-bib entry and the typed-bibliography entry plausibly describe the same work?
    Compares significant title words (>= 4 letters); incompatible only when (almost) nothing is shared."""
    f = master_entry.fields_dict
    mt = " ".join(f[k].value for k in ("title", "subtitle", "booktitle", "journaltitle", "journal") if k in f)
    tf = typed["fields"]
    tt = " ".join(tf.get(k, "") for k in ("title", "subtitle", "booktitle", "booksubtitle", "journal"))
    a, b = _title_words(mt), _title_words(tt)
    if not a or not b:
        return True                      # nothing to compare: keep the old behavior
    return len(a & b) / min(len(a), len(b)) >= 0.34



def _same_work(entry, typed: dict) -> bool:
    """Could this existing bib entry be the work the typed reference describes? Title + subtitle words of the
    shorter one mostly occur in the longer ("Aristotle" + subtitle vs "Aristotle. Topics. Books I and VIII")."""
    f = entry.fields_dict
    a = _title_words(" ".join(str(f[k].value) for k in ("title", "subtitle") if k in f))
    b = _title_words(" ".join(typed["fields"].get(k, "") for k in ("title", "subtitle")))
    if not a or not b:
        return True                      # nothing to compare: leave the key alone
    return len(a & b) / min(len(a), len(b)) >= 0.6


def rekey_collisions(chapter_index: list[dict], known: dict) -> list[tuple[str, str]]:
    """A drafted key (surname + year) may already belong to ANOTHER work in volume.bib or the master bib.
    Citing it would silently print that other work, and the draft would never be written. Give such drafts
    a free key instead. Returns (old, new) pairs."""
    used = set(known) | {e["key"] for e in chapter_index}
    renamed = {}
    for e in chapter_index:
        old = e["key"]
        if not any(not _same_work(x, e) for x in known.get(old, [])) or any(_same_work(x, e) for x in known.get(old, [])):
            continue
        base = re.sub(r"(?<=\d{4})[a-z]$", "", old)
        new = next(base + c for c in "abcdefghijklmnopqrstuvwxyz" if base + c not in used)
        used.add(new)
        e["key"] = new
        renamed[old] = new
    for e in chapter_index:
        x = e["fields"].get("crossref")
        if x in renamed:
            e["fields"]["crossref"] = renamed[x]
    return sorted(renamed.items())


# ---------------------------------------------------------------------------
# a/b/c year letters, read from the author's own bibliography (--docx)
# ---------------------------------------------------------------------------
# "Ferreira-Lund 2025b" can only be told apart from 2025a/2025c by the author's
# reference list, which labels them. With --docx, those labels are read from the
# docx's bibliography paragraphs and each is matched to a candidate entry by title.
LETTER_TITLES: dict = {}        # (first surname lower, "2025b") -> title text from the docx


def _norm_words(s: str) -> list[str]:
    s = re.sub(r"\\[a-z]+\{|[{}\\]", "", s or "")
    return re.findall(r"\w+", s.lower())


def load_letter_titles(docx: Path) -> int:
    import subprocess
    try:
        txt = subprocess.run(["pandoc", str(docx), "-t", "plain", "--wrap=none"], capture_output=True,
                             text=True, check=True).stdout
    except Exception as exc:                       # noqa: BLE001
        print(f"  (could not read year letters from {docx.name}: {exc})")
        return 0
    for ln in txt.splitlines():
        m = re.match(r"^\s*(?P<au>[^()]{2,160}?)\s*\((?P<yr>(?:1[5-9]|20)\d\d[a-z])\)\s*(?P<rest>.+)$", ln)
        if not m:
            continue
        sur = re.split(r",| and ", m.group("au").strip())[0].strip().lower()
        rest = m.group("rest").lstrip(" .,")
        q = re.match(r"[\"“‘'](.+?)[,.]?[\"”’']", rest)
        title = q.group(1) if q else re.split(r"\.\s|\.$", rest)[0]
        LETTER_TITLES[(sur, m.group("yr"))] = title
    return len(LETTER_TITLES)


def pick_by_letter(cands: list, surnames: list[str], yr: str):
    """Narrow several same-author-same-year candidates to the one the docx's
    bibliography labels with this year letter; None if that can't be decided."""
    if len(yr) < 5 or not LETTER_TITLES:
        return None
    want = LETTER_TITLES.get((surnames[0].lower(), yr))
    if not want:
        return None
    ww = set(_norm_words(want))
    scored = []
    for e in cands:
        f = e.fields_dict
        t = (f["title"].value if "title" in f else "") + " " + (f["subtitle"].value if "subtitle" in f else "")
        ew = set(_norm_words(t))
        if ew and ww:
            scored.append((len(ew & ww) / len(ew | ww), e))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] < 0.5:
        return None
    best = [e for sc, e in scored if sc >= scored[0][0] - 1e-9]
    if len(best) > 1:      # the same work under two keys: take the volume's own, then the plainest key
        best.sort(key=lambda e: (e.key not in PREFERRED_KEYS, "nosource" in (e.fields_dict["keywords"].value if "keywords" in e.fields_dict else ""), e.key))
    return best[0]


def _page_span(s: str):
    """'189--91' -> (189, 191); '297' -> (297, 297); None if there is no page number."""
    m = re.search(r"(\d+)(?:\s*(?:--|–|-)\s*(\d+))?", s or "")
    if not m:
        return None
    lo, hi = m.group(1), m.group(2) or m.group(1)
    if len(hi) < len(lo):                      # abbreviated end: 189--91, 1021--4
        hi = lo[: len(lo) - len(hi)] + hi
    lo, hi = int(lo), int(hi)
    return (lo, hi) if hi >= lo else (lo, lo)


def pick_by_pages(auto: list[dict], pages: str | None) -> list[dict]:
    """Same author + year twice (an edited volume and the editor's own chapter in it, 'Mertens 2012'):
    the cited pages decide when they fall inside exactly one entry's page range."""
    cited = _page_span(pages) if pages else None
    if not cited or len(auto) < 2:
        return auto
    inside = []
    for e in auto:
        span = _page_span(e["fields"].get("pages", ""))
        if span and span[0] <= cited[0] and cited[1] <= span[1]:
            inside.append(e)
    return inside if len(inside) == 1 else auto


def process_footnote_line(
    line: str,
    master_index,
    chapter_index: list[dict],
    parse_unmatched: bool,
    flag_unresolved: bool,
):
    matches = list(CITATION_RE.finditer(line))
    if not matches:
        return line, [], []

    resolved_entries = []
    unresolved = []
    # Process right-to-left so earlier match spans stay valid as we edit.
    new_line = line
    for m in reversed(matches):
        authors, year, pages = m.group("authors"), m.group("year"), m.group("pages")
        # "II, 1021" / "IV 1046" (volume + page/fragment numbers) is not an
        # author-year citation: a bare roman numeral is never a surname.
        if re.fullmatch(r"[IVXLC]+", authors.strip()):
            continue
        # Sentence-initial words and possessives are not citations: "In 1805, ...",
        # "Alleyne's 1881 translation". (A real possessive citation is rare enough
        # that skipping it silently is the safer default.)
        if authors.strip() in NON_AUTHOR_WORDS or re.search(r"['’]s$", authors.strip()):
            continue
        # "New York 2012", ", Oxford 1903": the place in an imprint, not an author-year citation
        before = line[: m.start()]
        if (authors.strip() == "York" and before.endswith("New ")) or (
                authors.strip() in bibparse._LABEL_PLACES and re.search(r"[,;(]\s*$", before)):
            continue
        # "(Cambridge: Cambridge University Press, 1953)": the publisher + year inside an imprint
        if re.search(r"\([^()]*:[^()]*$", before):
            continue
        # "Berlin, Boston: De Gruyter, 2020": a publisher right after "Place:"; "Nov. 2026" (a date); "Ill. 1952", "Reprint 1996"
        if re.search(r"[A-ZÀ-Þ][\w\-]+(?:,\s*[A-ZÀ-Þ][\w\-]+)*(?:\s+an\s+[A-ZÀ-Þ][\w\-]+)?:\s*$", before) \
                or authors.strip().rstrip(".") in NOT_SURNAMES_BEFORE_YEAR \
                or re.fullmatch(r"(?:[A-Z]\.\s?)+", authors.strip()):
            continue
        surnames = split_surnames(authors)
        et_al = is_et_al(authors)

        def resolve(yr, span_end=None, pg=None):
            """-> (entry or None, reason)."""
            cands = find_candidates(surnames, yr, master_index, et_al)
            if len(cands) > 1:
                picked = pick_by_letter(cands, surnames, yr)
                if picked is not None:
                    cands = [picked]
            # "Valenti 1994b" must not land on the only 1994 entry when that one is keyed ...1994a
            lm = re.search(r"\d{4}([a-z])$", yr)
            if lm and len(cands) == 1:
                km = re.search(r"\d{4}([a-z])$", cands[0].key)
                if km and km.group(1) != lm.group(1):
                    cands = []
            if len(cands) == 1:
                # Same author + year is not proof of the same work (Whitcombe 1998 can be an article
                # in the master bib and a book in this chapter): when the chapter's own typed
                # bibliography has an entry for this author + year whose title shares nothing
                # with the master entry's, trust the typed bibliography instead.
                if parse_unmatched and chapter_index:
                    auto = bibparse.find_candidates(surnames, yr, chapter_index)
                    if len(auto) == 1 and not titles_compatible(cands[0], auto[0]):
                        TITLE_MISMATCHES.add((m.group(0).strip(), cands[0].key, auto[0]["key"]))
                        return AutoParsedEntry(auto[0]), ""
                return cands[0], ""
            if parse_unmatched and chapter_index:
                auto = bibparse.find_candidates(surnames, yr, chapter_index)
                if et_al:
                    auto = [e for e in auto if len(e["surnames"]) > 1]
                if len(auto) > 1 and span_end:   # "Lindqvist 1983--1993": the entry whose imprint spans that
                    auto = [e for e in auto if e.get("span_end") == span_end] or auto
                if len(auto) > 1:               # "Mertens 2012, 189--91": the chapter whose pages contain it
                    auto = pick_by_pages(auto, pg)
                if len(auto) == 1:
                    return AutoParsedEntry(auto[0]), ""
                if len(auto) > 1:
                    return None, (f"{len(auto)} ambiguous matches in the chapter's bibliography "
                                  f"({', '.join(sorted(e['key'] for e in auto))}) -- cite with a/b "
                                  "suffix or link by hand")
            if not cands and parse_unmatched and chapter_index:
                same = [e for e in chapter_index
                        if all(any(bibparse.surname_in(s, es) for es in e["surnames"]) for s in surnames)]
                if same:       # e.g. cited "Albrecht 2023", listed "Albrecht 2022"
                    yrs = ", ".join(sorted({e.get("year_raw", e["year"]) for e in same}))
                    return None, f"no match for that year (the chapter's bibliography lists {yrs})"
            return None, ("no match" if not cands else f"{len(cands)} ambiguous matches")

        span_end = None
        if m.group("yextra") and re.match(r"\s?(?:--|–)", m.group("yextra")):
            tail_digits = re.search(r"\d+", m.group("yextra")).group(0)
            span_end = tail_digits if len(tail_digits) == 4 else year[:4][: 4 - len(tail_digits)] + tail_digits

        # "Gladisch 1841--1844, 1852, 1858": the "pages" are really more years of the same author
        if pages and re.fullmatch(r"(?:1[5-9]|20)\d{2}[a-z]?(?:,\s*(?:1[5-9]|20)\d{2}[a-z]?)*", pages):
            years = [year] + re.split(r",\s*", pages)
            found = [resolve(y, span_end if i == 0 else None) for i, y in enumerate(years)]
            if all(e for e, _ in found):
                resolved_entries.extend(e for e, _ in found)
                cite = "[" + "; ".join(f"@{e.key}" for e, _ in found) + "]"
                new_line = new_line[: m.start()] + cite + new_line[m.end():]
                note_year_extra(m)
                continue

        entry, reason = resolve(year, span_end, pages)
        if entry is not None:
            resolved_entries.append(entry)
            # "Hensley (1994)" and "Hensley 1994" both become [@key]: inside a footnote
            # footnote-citation-brackets.lua strips the parentheses, so it prints bare "Hensley 1994"
            cite = f"[@{entry.key}, {pages}]" if pages else f"[@{entry.key}]"
            new_line = new_line[: m.start()] + cite + new_line[m.end():]
            note_year_extra(m)
            continue

        unresolved.append((m.group(0), reason))
        if flag_unresolved:
            original = m.group(0)
            flagged = f"=={original}=="
            new_line = new_line[: m.start()] + flagged + new_line[m.end():]

    return new_line, resolved_entries, unresolved


# ---------------------------------------------------------------------------
# Citations in the main text (not footnotes)
# ---------------------------------------------------------------------------
# "(Ross 1924, 2.420--1; cf. Mertens 2012, 189)" -> [@ross1924, 2.420--1; cf. @mertens2012b, 189]
# "Shorey (1884, 31--9; 1903, 82)"             -> Shorey [-@shorey1884, 31--9; -@shorey1903, 82]
# The author's own words stay as typed; only the parenthesis becomes a pandoc citation, and only
# when EVERY part of it resolves (a parenthesis with anything else in it is left alone).
_BODY_YEAR = r"(?:1[5-9]|20)\d{2}[a-z]?"
_BODY_NAME = r"(?:(?:[Dd]e|[Vv]an|[Vv]on|[Dd]er|[Dd]en|[Dd]es|[Dd]u|[Ll]a|[Ll]e)\s+)*[A-ZÀ-Þ][\w'’-]+"
BODY_NARR_RE = re.compile(
    r"(?<![\w@\-])(?P<name>(?:" + _BODY_NAME + r"\s+)?" + _BODY_NAME
    + r"(?:\s+(?:and|&)\s+" + _BODY_NAME + r"|\s+et\s+al\.)?)\s+\((?P<inner>" + _BODY_YEAR + r"[^()\[\]]*)\)")
BODY_PAREN_RE = re.compile(r"(?<![\w\]])\((?P<inner>[^()\[\]]*?" + _BODY_YEAR + r"[^()\[\]]*)\)")
_BODY_PREFIX = re.compile(r"^(?P<pre>(?:cf\.|see(?:\s+also)?|e\.\s?g\.,?|esp\.|also|pace|contra)\s+)", re.I)
_BODY_YEAR_SEG = re.compile(r"^" + _BODY_YEAR + r"(?:\s*(?:--|–)\s*\d{2,4})?(?:[,:]\s*.+)?$")
_BODY_CITE_SEG = re.compile(r"^" + _BODY_NAME + r"(?:\s+(?:and|&)\s+" + _BODY_NAME + r"|\s+et\s+al\.)?,?\s+" + _BODY_YEAR + r"\b")
_BIB_HEADING = re.compile(r"^#+\s*(?:\**)?(?:Bibliography|References|Works\s+Cited|Bibliographical\s+references)", re.I)


def _resolve_one(s, master_index, chapter_index, parse_unmatched):
    """'Ross 1924, 2.420--1' -> ('@ross1924, 2.420--1', [entry], None) or (None, [], reason)."""
    out, res, unres = process_footnote_line(s, master_index, chapter_index, parse_unmatched, False)
    out = out.strip()
    m = re.fullmatch(r"\[(@[^\[\]]+)\]", out)
    if m and len(res) == 1:
        return m.group(1), res, None
    return None, [], (unres[0][1] if unres else "not recognised as a citation")


def process_body(text, master_index, chapter_index, parse_unmatched):
    """Link author-year citations in the main text. Returns (new_text, resolved_entries, unresolved)."""
    resolved, unresolved = [], []
    out_lines = []
    in_comment = in_front = False
    in_bib = False
    for i, line in enumerate(text.split("\n")):
        if i == 0 and line.strip() == "---":
            in_front = True
            out_lines.append(line)
            continue
        if in_front:
            in_front = line.strip() not in ("---", "...")
            out_lines.append(line)
            continue
        if in_comment:
            in_comment = "-->" not in line
            out_lines.append(line)
            continue
        if line.lstrip().startswith("<!--"):
            in_comment = "-->" not in line
            out_lines.append(line)
            continue
        if _BIB_HEADING.match(line):
            in_bib = True
        elif line.startswith("#"):
            in_bib = False
        if in_bib or line.startswith("[^") or line.startswith("#") or not line.strip():
            out_lines.append(line)
            continue

        def narr(m):
            name, segs = m.group("name"), [x.strip() for x in m.group("inner").split(";")]
            if not all(_BODY_YEAR_SEG.match(x) for x in segs):
                return m.group(0)
            words = name.split()
            tries = [name] + ([" ".join(words[1:])] if len(words) > 1 and not re.search(r"\b(?:and|&|al\.)", name) else [])
            reason = ""
            for nm in tries:
                parts, ents = [], []
                for x in segs:
                    c, e, reason = _resolve_one(f"{nm} {x}", master_index, chapter_index, parse_unmatched)
                    if c is None:
                        break
                    parts.append("-" + c)
                    ents += e
                else:
                    resolved.extend(ents)
                    return f"{name} [{'; '.join(parts)}]"
            if reason and reason != "no match":     # no entry at all for that name: life dates, not a citation
                unresolved.append((f"(main text) {m.group(0)}", reason))
            return m.group(0)

        def paren(m):
            segs = [x.strip() for x in m.group("inner").split(";")]
            parts, ents, last, looked = [], [], None, False
            for x in segs:
                pm = _BODY_PREFIX.match(x)
                pre = pm.group("pre") if pm else ""
                core = x[len(pre):].strip()
                if _BODY_YEAR_SEG.match(core):
                    if not last:
                        if len(segs) == 1 and re.fullmatch(_BODY_YEAR + r"[,:]\s*[\d.ivxlc]+(?:\s*(?:--|–|-)\s*[\d.ivxlc]+)?", core):
                            unresolved.append((f"(main text) {m.group(0)}", "year without a name -- the author is "
                                               "named earlier in the sentence; link by hand, e.g. Name [-@key, pages]"))
                        return m.group(0)
                    core = f"{last} {core}"
                elif not _BODY_CITE_SEG.match(core):
                    if looked:
                        unresolved.append((f"(main text) {m.group(0)}", "parenthesis mixes citations with other text -- link by hand"))
                    return m.group(0)
                looked = True
                c, e, reason = _resolve_one(core, master_index, chapter_index, parse_unmatched)
                if c is None:
                    if not (reason == "no match" and re.match(_BODY_NAME + r",\s", core)):   # "(Leipzig, 1780)"
                        unresolved.append((f"(main text) {m.group(0)}", reason))
                    return m.group(0)
                cm = CITATION_RE.match(core)
                last = cm.group("authors") if cm else last
                parts.append(pre + c)
                ents += e
            resolved.extend(ents)
            return "[" + "; ".join(parts) + "]"

        line = BODY_NARR_RE.sub(narr, line)
        line = BODY_PAREN_RE.sub(paren, line)
        out_lines.append(line)
    return "\n".join(out_lines), resolved, unresolved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", required=True, type=Path)
    ap.add_argument("--master-bib", required=True, type=Path)
    ap.add_argument("--apply", action="store_true", help="rewrite the chapter and bib/volume.bib (default: dry run)")
    ap.add_argument(
        "--flag-unresolved",
        action="store_true",
        default=True,
        help="wrap unresolved citations in an .editorial comment on --apply (default: on)",
    )
    ap.add_argument(
        "--parse-unmatched",
        action="store_true",
        default=False,
        help="for citations with no match in --master-bib, try drafting a BibTeX entry from the "
        "chapter's own typed bibliography section instead of only flagging it (default: off)",
    )
    ap.add_argument(
        "--from-footnotes",
        action="store_true",
        default=False,
        help="for papers with NO bibliography, where the first reference to a work is written out in "
        "full in a footnote and later ones are short titles (\"Varga, *Jacob Brucker ...*, 109\"): "
        "turn those into [@key, pages] citations -- see scripts/bibliography/footnote_citations.py. Full references "
        "become entries (matched to your master bib first, otherwise drafted from the footnote text and "
        "flagged AUTO-GENERATED). Default: off.",
    )
    ap.add_argument(
        "--strip-typed-bibliography",
        action="store_true",
        default=False,
        help="on --apply, if every footnote citation in the chapter resolved (none left "
        "unresolved), remove the chapter's own typed bibliography section -- citeproc now "
        "renders bib/volume.bib automatically, so the typed list is redundant and would "
        "otherwise produce a duplicate bibliography in the built docx. Refuses (leaves the "
        "chapter's typed bibliography in place) if any citations are still unresolved, since "
        "it's still needed as a --parse-unmatched fallback source until then. Default: off.",
    )
    ap.add_argument(
        "--force-strip",
        action="store_true",
        default=False,
        help="with --strip-typed-bibliography, remove the typed bibliography section even if "
        "citations are still unresolved. The unresolved citations stay in the footnotes as "
        "plain text (flagged .editorial, same as always) -- nothing about what's cited is "
        "lost -- but the chapter's own typed bibliography, which may have held the full "
        "publication details (publisher, place, etc.) needed to hand-complete those entries, "
        "is gone once this runs. Prints the list of still-unresolved citations so you have a "
        "record of what to look up. Default: off.",
    )
    ap.add_argument("--no-body", action="store_true", default=False,
                    help="only link citations in footnotes, not in the main text")
    ap.add_argument("--docx", type=Path, default=None,
                    help="the author's Word file: its bibliography labels same-year works a/b/c, "
                    "which lets \"Smith 2025b\" pick the right entry instead of staying ambiguous")
    args = ap.parse_args()
    args.master_bib = args.master_bib.expanduser()

    master_index = load_bib_index(args.master_bib)
    if args.docx:
        n = load_letter_titles(args.docx.expanduser())
        print(f"{args.md.name}: read {n} year-lettered bibliography entr{'y' if n==1 else 'ies'} from {args.docx.name}\n")
    # bib/volume.bib is searched too, so an entry the volume already has
    # resolves even when the master export lacks it (or keys it differently)
    PREFERRED_KEYS.update(existing_keys(VOLUME_BIB))
    if VOLUME_BIB.exists():
        # skip a volume row only when the master has the same key AND year: a master entry that
        # merely shares the key (a different work, or another year) must not hide the volume's own
        master_sigs = {(row["entry"].key, row["year"]) for row in master_index}
        master_index += [r for r in load_bib_index(VOLUME_BIB) if (r["entry"].key, r["year"]) not in master_sigs]
    text = args.md.read_text(encoding="utf-8")
    text = unwrap_pipeline_flags(text)
    text = unwrap_previous_report(text)

    chapter_index = bibparse.build_index(text) if args.parse_unmatched else []
    known: dict = {}
    for path in (VOLUME_BIB, args.master_bib):
        if path.exists():
            for key, entry in load_bib_by_key(path).items():
                known.setdefault(key, []).append(entry)
    for old, new in rekey_collisions(chapter_index, known):
        print(f"key collision: @{old} is already a different work -- the typed reference is drafted as @{new}")
    if args.parse_unmatched:
        print(f"{args.md.name}: found {len(chapter_index)} entr{'y' if len(chapter_index)==1 else 'ies'} "
              f"in the chapter's own typed bibliography\n")

    already_in_volume = existing_keys(VOLUME_BIB)
    all_resolved_entries = []
    all_unresolved = []

    fn_ctx = None
    if args.from_footnotes:
        import footnote_citations as fncite
        fn_ctx = fncite.Context(master_index, already_in_volume, text, typed=chapter_index)
        print(f"{args.md.name}: {len(fn_ctx.chapter)} full reference(s) found in the footnotes\n")
        # the author-year pass ("Garner 2017", "Hirschfeld 1964") can now also land on the footnotes' full references
        chapter_index = chapter_index + [e for e in fn_ctx.chapter if e not in chapter_index]

    def replace_line(m):
        line = m.group(0)
        fn_resolved, fn_unresolved = [], []
        if fn_ctx is not None:
            line, fn_resolved, fn_unresolved = fncite.process_line(
                line, fn_ctx, AutoParsedEntry, args.apply and args.flag_unresolved)
            all_resolved_entries.extend(fn_resolved)
            all_unresolved.extend(fn_unresolved)
            if fn_unresolved and "==" in line:
                return line            # already highlighted; don't let the Author-Year pass re-flag it
        saved_imprints = []
        if fn_ctx is not None:
            line, saved_imprints = fncite.hide_imprints(line, fn_ctx.modern)
        new_line, resolved, unresolved = process_footnote_line(
            line, master_index, chapter_index, args.parse_unmatched, args.apply and args.flag_unresolved
        )
        if fn_ctx is not None:
            new_line = fncite.restore_imprints(new_line, saved_imprints)
        all_resolved_entries.extend(resolved)
        all_unresolved.extend(unresolved)
        return new_line

    new_text = FOOTNOTE_LINE_RE.sub(replace_line, text)
    if not args.no_body:
        new_text, body_resolved, body_unresolved = process_body(
            new_text, master_index, chapter_index, args.parse_unmatched)
        all_resolved_entries.extend(body_resolved)
        all_unresolved.extend(body_unresolved)

    # A chapter entry with `crossref = {volume}` ("In Mertens 2012, 297--334") needs that volume in
    # volume.bib too, even when no citation in the text resolves to the volume itself (it may never
    # be cited, or only ambiguously): pull the crossref target in from the typed list / master bib.
    master_by_key = load_bib_by_key(args.master_bib)
    typed_by_key = {e["key"]: e for e in chapter_index}
    have = {e.key for e in all_resolved_entries}
    xref_added = []
    # ...including chapters linked on an earlier run, whose entries are already in volume.bib
    vol_by_key = load_bib_by_key(VOLUME_BIB) if VOLUME_BIB.exists() else {}
    doc_keys = {m.group(1).rstrip(".,;:!?") for m in EXISTING_KEY_RE.finditer(text)}
    queue = list(all_resolved_entries) + [vol_by_key[k] for k in sorted(doc_keys) if k in vol_by_key]
    while queue:
        e = queue.pop()
        if isinstance(e, AutoParsedEntry):
            parent = e._parsed["fields"].get("crossref", "")
        else:
            fd = getattr(e, "fields_dict", None) or {}
            parent = str(fd["crossref"].value) if "crossref" in fd else ""
        parent = parent.strip()
        if not parent or parent in have or parent in already_in_volume:
            continue
        if parent in typed_by_key:
            pe = AutoParsedEntry(typed_by_key[parent])
        elif parent in master_by_key:
            pe = master_by_key[parent]
        else:
            all_unresolved.append((f"crossref = {{{parent}}} in @{e.key}",
                                   "the volume it points to is in neither the typed bibliography nor your master bib"))
            continue
        have.add(parent)
        all_resolved_entries.append(pe)
        queue.append(pe)
        xref_added.append((parent, e.key))

    resolved_keys = sorted({e.key for e in all_resolved_entries})
    new_keys = [k for k in resolved_keys if k not in already_in_volume]
    auto_keys = {e.key for e in all_resolved_entries if isinstance(e, AutoParsedEntry)}

    # Pick up citations that were ALREADY in [@key] form in the document
    # (the chapter or its baseline may have started that way, or an
    # earlier hand-edit added one directly) rather than only ones this
    # script itself just resolved from "Author Year" text. Scans the
    # whole document, not just footnotes, since an already-linked
    # citation can sit in the main body too.
    used_keys = {
        m.group(1).rstrip(".,;:!?")      # "@key." -- trailing punctuation is not part of a pandoc key
        for m in EXISTING_KEY_RE.finditer(re.sub(r"\A---\n.*?\n---\n", "", new_text, count=1, flags=re.S))
        if m.group(1) != "citekey"
    }
    existing_key_new_entries = {}  # key -> bibtexparser Entry, to append to volume.bib
    for key in sorted(used_keys):
        if key in already_in_volume or key in new_keys:
            continue  # already covered by the resolution above, or already in volume.bib
        entry = master_by_key.get(key)
        if entry is not None:
            existing_key_new_entries[key] = entry
        else:
            all_unresolved.append(
                (f"@{key}", "already used in the document, in [@key] form, but not found in "
                 "bib/volume.bib or your master bib -- add the entry to bib/volume.bib by hand")
            )

    print(f"{args.md.name}: {len(resolved_keys)} distinct citation(s) resolved, {len(all_unresolved)} unresolved instance(s)")
    if resolved_keys:
        print("\nresolved:")
        for k in resolved_keys:
            tags = []
            if k not in already_in_volume:
                tags.append("new -> bib/volume.bib")
            else:
                tags.append("already in bib/volume.bib")
            if k in auto_keys:
                tags.append("AUTO-GENERATED from typed bibliography, verify")
            print(f"  @{k} ({'; '.join(tags)})")
    if xref_added:
        print("\nvolume(s) added because a chapter entry points to them (crossref), not because they are cited:")
        for parent, child in sorted(set(xref_added)):
            print(f"  @{parent} <- @{child}")
    if existing_key_new_entries:
        print(f"\nalready-linked [@key] citation(s) found in the document, entry copied from your master bib:")
        for k in existing_key_new_entries:
            print(f"  @{k} (new -> bib/volume.bib)")
    if YEAR_EXTRA_NOTES:
        print("\nyear range / original date folded into the citekey (the extra year is not kept in "
              "the citation; check the bib entry carries it if it matters):")
        for t_ in sorted(set(YEAR_EXTRA_NOTES)):
            print(f"  \"{t_}\"")
    if TITLE_MISMATCHES:
        print("\nmaster-bib match REJECTED (same author + year, but the title differs from the chapter's own "
              "typed bibliography), typed entry used instead:")
        for cite_, mk, tk in sorted(TITLE_MISMATCHES):
            print(f"  \"{cite_}\": not @{mk} -> @{tk}")
    if all_unresolved:
        print("\nunresolved (left as plain text" + (", ==highlighted== and listed in a REVIEW-at-top note" if args.apply else "") + "):")
        for text_, reason in sorted(set(all_unresolved)):
            print(f"  \"{text_}\" -- {reason}")
    if args.parse_unmatched and auto_keys:
        print(
            f"\n{len(auto_keys)} of the resolved citations came from the chapter's own typed "
            "bibliography, not your master bib -- these are drafts. Check them in bib/volume.bib "
            "against the original entries before relying on them."
        )

    if not args.apply:
        print("\n(dry run -- nothing written; rerun with --apply to update the chapter and bib/volume.bib)")
        return

    if args.strip_typed_bibliography:
        if all_unresolved and not args.force_strip:
            print(
                f"\nNOT stripping the typed bibliography -- {len(all_unresolved)} citation(s) above are "
                "still unresolved and may need it as a fallback source; rerun once those are resolved, "
                "or pass --force-strip to remove it anyway."
            )
        elif all_unresolved and args.force_strip:
            stripped = bibparse.strip_bibliography_section(new_text)
            if stripped == new_text:
                print("\n--strip-typed-bibliography: no typed bibliography section found -- nothing to remove")
            else:
                new_text = stripped
                print(
                    f"\n--force-strip: removed the chapter's typed bibliography section despite "
                    f"{len(all_unresolved)} still-unresolved citation(s). Their full publication "
                    "details are no longer available in this file -- you'll need to look them up "
                    "to complete the flagged .editorial entries:"
                )
                for text_, reason in sorted(set(all_unresolved)):
                    print(f"  \"{text_}\" -- {reason}")
        else:
            stripped = bibparse.strip_bibliography_section(new_text)
            if stripped == new_text:
                print("\n--strip-typed-bibliography: no typed bibliography section found -- nothing to remove")
            else:
                new_text = stripped
                print("\nremoved the chapter's now-redundant typed bibliography section "
                      "(citeproc renders bib/volume.bib instead)")

    new_text = write_report(new_text, all_unresolved)
    args.md.write_text(new_text, encoding="utf-8")
    print(f"\nwrote {args.md}")

    all_new_keys = list(new_keys) + [k for k in existing_key_new_entries if k not in new_keys]
    if all_new_keys:
        by_key = {e.key: e for e in all_resolved_entries}

        def serialize(k):
            if k in existing_key_new_entries:
                return serialize_entry(existing_key_new_entries[k])
            e = by_key[k]
            return e.to_bibtex() if isinstance(e, AutoParsedEntry) else serialize_entry(e)

        addition = "\n\n" + "\n\n".join(serialize(k) for k in all_new_keys) + "\n"
        with VOLUME_BIB.open("a", encoding="utf-8") as f:
            f.write(addition)
        print(f"appended {len(all_new_keys)} new entr{'y' if len(all_new_keys)==1 else 'ies'} to {VOLUME_BIB}")


if __name__ == "__main__":
    main()
