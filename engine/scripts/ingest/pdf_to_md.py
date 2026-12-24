#!/usr/bin/env python3
"""
Heuristic PDF -> pandoc-markdown converter for `make ingest` (see ingest_docx.py).

    python3 scripts/ingest/pdf_to_md.py paper.pdf [-o out.md]

A PDF has no real paragraphs, footnotes or headings -- only positioned text --
so everything here is inferred from font sizes, styles and positions. It is a
STARTING POINT that is meant to be checked by eye (the ingest prints a short
report of what it was unsure about, and lists it in a comment at the top of
the file). Needs PyMuPDF:  pip install pymupdf

What it reconstructs
  - body text, joined into paragraphs (blank-line gaps, first-line indents,
    short last lines), including paragraphs that continue over a page break;
    end-of-line hyphenation is removed ("philo-/sophy" -> "philosophy")
  - footnotes: the numbered notes at the foot of each page become
    `[^n]: ...` definitions placed under the paragraph that cites them, and the
    raised numbers in the text become `[^n]`; numbers are checked for
    sequence (1, 2, 3, ...), which is what keeps this reliable; a note that
    runs on to the next page is stitched together
  - italics / bold, headings (all-bold or larger-type lines; level by size),
    smaller indented passages as block quotes
  - running headers/footers and page numbers are dropped
  - typographic punctuation is turned back into the plain form the chapters
    use (curly quotes -> straight, -- and --- for dashes)
Not handled: tables, images, columns, scanned (image-only) PDFs, small caps.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

try:
    import pymupdf as fitz  # PyMuPDF >= 1.24
except ImportError:  # pragma: no cover
    try:
        import fitz  # older name
    except ImportError:
        fitz = None

TERMINAL = tuple('.!?:;"”’)…»]*_’')
SENT_END = re.compile(r"[.!?…][\"”’')\]»*_]*$")


@dataclass
class Span:
    text: str
    size: float
    italic: bool
    bold: bool
    sup: bool
    font: str = ""


@dataclass
class Line:
    spans: list
    x0: float
    x1: float
    y0: float
    y1: float
    size: float
    page: int
    kind: str = "body"       # body | quote | note | skip

    @property
    def text(self) -> str:
        return "".join(s.text for s in self.spans)

    @property
    def all_bold(self) -> bool:
        t = [s for s in self.spans if s.text.strip()]
        return bool(t) and all(s.bold for s in t)


@dataclass
class Report:
    notes: list = field(default_factory=list)

    def add(self, msg: str) -> None:
        if msg not in self.notes:
            self.notes.append(msg)


# --------------------------------------------------------------------------
# extraction
# --------------------------------------------------------------------------

def _span_style(s: dict) -> tuple[bool, bool, bool]:
    f, font = s["flags"], s["font"].lower()
    italic = bool(f & 2) or "italic" in font or "oblique" in font
    bold = bool(f & 16) or "bold" in font or "black" in font
    return italic, bold, bool(f & 1)


def extract_lines(doc) -> list[list[Line]]:
    """Per page: lines, with fragments on the same baseline merged and spans styled."""
    pages = []
    for pno, page in enumerate(doc):
        raw = []
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                spans = []
                for s in l["spans"]:
                    if not s["text"]:
                        continue
                    it, bo, sup = _span_style(s)
                    spans.append(Span(s["text"], s["size"], it, bo, sup, s["font"]))
                if not spans or not "".join(s.text for s in spans).strip():
                    continue
                x0, y0, x1, y1 = l["bbox"]
                raw.append([spans, x0, x1, y0, y1])
        raw.sort(key=lambda r: (round(r[3] / 3), r[1]))
        merged: list[list] = []
        for r in raw:
            if merged:
                m = merged[-1]
                overlap = min(m[4], r[4]) - max(m[3], r[3])
                if overlap > 0.5 * min(m[4] - m[3], r[4] - r[3]) and r[1] >= m[1] - 1:
                    gap = r[1] - m[2]
                    last, first = m[0][-1].text, r[0][0].text
                    if gap > 1.5 and not last.endswith(" ") and not first.startswith(" "):
                        r[0].insert(0, Span(" ", r[0][0].size, False, False, False))
                    m[0].extend(r[0]); m[2] = max(m[2], r[2]); m[3] = min(m[3], r[3]); m[4] = max(m[4], r[4])
                    continue
            merged.append(r)
        lines = []
        for spans, x0, x1, y0, y1 in merged:
            cnt = Counter()
            for s in spans:
                if s.text.strip():
                    cnt[round(s.size, 1)] += len(s.text)
            size = cnt.most_common(1)[0][0] if cnt else spans[0].size
            lines.append(Line(spans, x0, x1, y0, y1, size, pno))
        pages.append(lines)
    return pages


# --------------------------------------------------------------------------
# text helpers
# --------------------------------------------------------------------------

PUA = re.compile("[-]")
_MAP = {"‘": "'", "’": "'", "“": '"', "”": '"', "—": "---", "–": "--",
        "…": "...", " ": " ", " ": " ", " ": " ", "­": "", "ﬁ": "fi", "ﬂ": "fl",
        "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}


def clean_text(t: str, rep: Report) -> str:
    for a, b in _MAP.items():
        t = t.replace(a, b)
    if PUA.search(t):
        rep.add("private-use characters (usually a symbol-font dash or bullet) were replaced by ==[?]== -- check: "
                + ", ".join(sorted({f"U+{ord(c):04X}" for c in PUA.findall(t)})))
        t = PUA.sub("==[?]==", t)
    return t


def escape_md(t: str) -> str:
    t = t.replace("\\", "\\\\")
    t = re.sub(r"([*_\[\]<>])", r"\\\1", t)
    t = re.sub(r"(?<![\w])'", r"\\'", t) if False else t
    return t


def render_spans(spans: list, rep: Report, *, strip_sup_numbers: bool = False, refs=None) -> str:
    """Spans -> markdown with *italic*/**bold**; marks emphasis only where the style actually changes."""
    parts: list[tuple[str, bool, bool]] = []
    for s in spans:
        txt = clean_text(s.text, rep)
        if not txt:
            continue
        if refs is not None and s.sup and re.fullmatch(r"\s*\d{1,3}\s*", txt):
            parts.append((f"\x00REF{int(txt)}\x00", False, False))
            continue
        txt = escape_md(txt) if "==[?]==" not in txt else "==[?]==".join(escape_md(x) for x in txt.split("==[?]=="))
        if parts and parts[-1][1:] == (s.italic, s.bold) and "\x00REF" not in parts[-1][0]:
            parts[-1] = (parts[-1][0] + txt, s.italic, s.bold)
        else:
            parts.append((txt, s.italic, s.bold))
    out = []
    for txt, it, bo in parts:
        if "\x00REF" in txt or not (it or bo) or not txt.strip():
            out.append(txt)
            continue
        lead = txt[: len(txt) - len(txt.lstrip())]
        trail = txt[len(txt.rstrip()):]
        core = txt.strip()
        mark = "***" if (it and bo) else "**" if bo else "*"
        out.append(f"{lead}{mark}{core}{mark}{trail}")
    s = "".join(out)
    s = re.sub(r"\*\* \*\*|\* \*(?=\S)", lambda m: " " if m.group(0) == "** **" else m.group(0), s)
    return s


def join_lines(chunks: list[str]) -> str:
    """Join rendered lines into one paragraph; remove end-of-line hyphenation."""
    out = ""
    for c in chunks:
        c = c.strip()
        if not c:
            continue
        if not out:
            out = c
        elif re.search(r"[A-Za-zÀ-ÿͰ-Ͽἀ-῿]-$", out) and re.match(r"[a-zà-ÿͰ-Ͽἀ-῿]", c):
            out = out[:-1] + c                     # philo- / sophy
        else:
            out += " " + c
    return re.sub(r"[ \t]{2,}", " ", out)



# --------------------------------------------------------------------------
# broken ligatures: some PDFs (e.g. exported from Pages/iOS) store "fi" / "ft" as
# one glyph that the text layer reports as "3", "]" or a stray capital: "3nd", "a]er", "SuT"
# --------------------------------------------------------------------------

LIGATURES = ["fi", "fl", "ff", "ffi", "ffl", "ft"]
_SUFFIXES = ["s", "es", "ed", "d", "ing", "ly", "er", "ers", "ness", "ism", "ist", "ists", "ity", "al", "ic", "ous",
             "ful", "less", "ment", "ments", "tion", "ation", "ations", "able", "ably"]
_WORD_CHARS = r"[A-Za-zÀ-ÖØ-öø-ÿ\u0100-\u024f0-9\]\[]"


def load_dictionary() -> set[str]:
    """Words from the spelling dictionaries shipped with the repo (or the system's), lower-cased."""
    from pathlib import Path
    from project import ROOT as here
    cands = [here / "style/vale/styles/config/dictionaries/en_US.dic", here / "style/vale/styles/config/dictionaries/en_GB.dic",
             Path("/usr/share/hunspell/en_US.dic"), Path("/usr/share/dict/words"),
             Path("/Library/Spelling/en_US.dic"), Path("/opt/homebrew/share/hunspell/en_US.dic")]
    words: set[str] = set()
    for p in cands:
        try:
            with open(p, encoding="utf-8", errors="ignore") as fh:
                for i, ln in enumerate(fh):
                    if i == 0 and ln.strip().isdigit():
                        continue
                    w = ln.split("/")[0].strip().lower()
                    if w:
                        words.add(w)
        except OSError:
            continue
    return words


def _valid(word: str, D: set[str], V: set[str]) -> bool:
    w = word.lower().strip("'’-")
    if not w:
        return False
    if w in D or w in V:
        return True
    for suf in _SUFFIXES:
        if w.endswith(suf) and (w[: -len(suf)] in D or w[: -len(suf)] + "e" in D):
            return True
    if w.endswith("ies") and w[:-3] + "y" in D:
        return True
    if w.endswith("ied") and w[:-3] + "y" in D:
        return True
    return False


def _weak_valid(word: str, D: set[str], V: set[str]) -> bool:
    w = word.lower()
    return len(w) >= 4 and any(v.startswith(w) and len(v) > len(w) for v in (D | V))


def repair_ligatures(pages: list[list["Line"]], rep: Report) -> None:
    D = load_dictionary()
    if len(D) < 1000:
        return                                           # no dictionary: leave the text alone
    tok_re = re.compile(rf"{_WORD_CHARS}+(?:['’\-]{_WORD_CHARS}+)*")
    spans = [s for pl in pages for l in pl for s in l.spans]
    def suspicious(tok: str) -> list[int]:
        pos = []
        if re.fullmatch(r"\d*1st|\d*2nd|\d*3rd|\d+th|\d+|\d+[-–]\d+", tok) or len(re.findall(r"[A-Za-zÀ-ÿ]", tok)) < 2:
            return pos
        for i, c in enumerate(tok):
            prev = tok[i - 1] if i else ""
            nxt = tok[i + 1] if i + 1 < len(tok) else ""
            if c.isdigit() and (prev.isalpha() or nxt.isalpha()) and not (prev.isdigit() or nxt.isdigit()):
                pos.append(i)
            elif c in "[]" and prev.isalpha() and nxt.isalpha():
                pos.append(i)
            elif c.isupper() and prev.islower() and (not nxt or nxt.islower()):
                pos.append(i)
        return pos

    V = set()                                            # intact words of the document itself
    for s in spans:
        for t in tok_re.findall(s.text):
            if re.fullmatch(r"[A-Za-zÀ-ÿ]+", t) and not suspicious(t):
                V.add(t.lower())

    learned: dict[tuple[str, str], Counter] = {}
    pending: list[tuple[Span, str]] = []
    fixed = Counter()

    def fix_token(tok: str):
        """-> (new token | None, [(char, lig)])"""
        pos = suspicious(tok)
        if not pos or _valid(tok, D, V):
            return None, []
        chars = sorted({tok[i] for i in pos})
        best = None
        for lig_combo in _product(chars):
            cand = tok
            for c, lig in lig_combo:
                cand = cand.replace(c, lig)
            if _valid(cand, D, V):
                best = (cand, lig_combo)
                break
        if best is None:                                  # "SuT" -> "Sufi" (a prefix of "Sufism" elsewhere in the text)
            for lig_combo in _product(chars):
                cand = tok
                for c, lig in lig_combo:
                    cand = cand.replace(c, lig)
                if _weak_valid(cand, D, V):
                    best = (cand, lig_combo)
                    break
        return (best[0], list(best[1])) if best else (None, [])

    def _product(chars):
        import itertools
        for combo in itertools.product(LIGATURES, repeat=len(chars)):
            yield list(zip(chars, combo))

    unresolved = Counter()
    for s in spans:
        def sub(m):
            tok = m.group(0)
            new, used = fix_token(tok)
            if new is None:
                if suspicious(tok) and not _valid(tok, D, V):
                    pending.append((s, tok))
                return tok
            for c, lig in used:
                learned.setdefault((s.font, c), Counter())[lig] += 1
                fixed[(s.font, c, lig)] += 1
            return new
        s.text = tok_re.sub(sub, s.text)
    # tokens the dictionary could not settle: apply the mapping this font has shown consistently
    for s, tok in pending:
        def sub2(m):
            t = m.group(0)
            if t != tok:
                return t
            out = t
            for i in suspicious(t):
                c = t[i]
                cnt = learned.get((s.font, c))
                if cnt and sum(cnt.values()) >= 3 and cnt.most_common(1)[0][1] / sum(cnt.values()) >= 0.8:
                    out = out.replace(c, cnt.most_common(1)[0][0])
                else:
                    unresolved[t] += 1
                    return t
            fixed[(s.font, "?", "inferred")] += 1
            return out
        s.text = tok_re.sub(sub2, s.text)
    if fixed:
        by = Counter()
        for (font, c, lig), n in fixed.items():
            if c != "?":
                by[(font, c, lig)] += n
        rep.add("broken ligature glyphs repaired (the PDF's text layer has them as stray characters): "
                + "; ".join(f"{font}: {c!r} -> {lig!r} x{n}" for (font, c, lig), n in sorted(by.items()))
                + " -- proofread words with fi/fl/ff/ft")
    if unresolved:
        rep.add("possible broken ligatures NOT repaired (check by hand): " + ", ".join(sorted(unresolved)[:15]))

# --------------------------------------------------------------------------
# page analysis
# --------------------------------------------------------------------------

def analyse(pages: list[list[Line]], heights: list[float], rep: Report):
    # body size: most common size among lines in the upper 60% of the pages
    sz = Counter()
    for pl, H in zip(pages, heights):
        for l in pl:
            if l.y0 < 0.6 * H:
                sz[l.size] += len("".join(s.text for s in l.spans).strip())
    body = sz.most_common(1)[0][0]

    # running headers/footers: text (digits dropped) that repeats on >= 3 pages in the top/bottom margin
    seen = Counter()
    for pl, H in zip(pages, heights):
        for l in pl:
            if l.y0 < 0.08 * H or l.y1 > 0.92 * H:
                seen[re.sub(r"\d+", "#", l.text.strip().lower())] += 1
    for pl, H in zip(pages, heights):
        for l in pl:
            t = l.text.strip()
            edge = l.y0 < 0.08 * H or l.y1 > 0.92 * H
            if edge and (re.fullmatch(r"[\divxlc]+|\d+\s*[/-]\s*\d+", t.lower())
                         or (len(pages) >= 4 and seen[re.sub(r"\d+", "#", t.lower())] >= 3)):
                l.kind = "skip"

    # footnote size: size of lines that look like numbered notes near the page foot
    fn_sizes = Counter()
    for pl, H in zip(pages, heights):
        for l in pl:
            if l.kind != "skip" and l.y0 > 0.5 * H and l.size < body - 0.9 and re.match(r"\s*\d{1,3}\s+\S", l.text):
                fn_sizes[l.size] += 1
    fn_size = fn_sizes.most_common(1)[0][0] if fn_sizes else None
    return body, fn_size


def classify(pages, heights, body, fn_size, rep: Report):
    """Mark note / quote / body lines; return notes {n: [lines]} in order."""
    notes: dict[int, list[Line]] = {}
    expected = 1
    cur = None
    for pl, H in zip(pages, heights):
        lines = [l for l in pl if l.kind != "skip"]
        if fn_size is not None:
            small = [l for l in lines if abs(l.size - fn_size) <= 0.3 and l.y0 > 0.35 * H]
        else:
            small = []
        # the first numbered note on this page (the number must be the expected one)
        start = None
        for l in small:
            m = re.match(r"\s*(\d{1,3})\b", l.text)
            if m and int(m.group(1)) == expected:
                start = l
                break
        last_body = max((l.y1 for l in lines if abs(l.size - body) <= 0.3 and l.y0 < 0.75 * H), default=0)
        for l in lines:
            is_note = False
            if small and l in small:
                if start is not None and l.y0 >= start.y0 - 0.5:
                    is_note = True
                elif l.y0 > last_body - 1 and (start is None or l.y0 < start.y0):
                    is_note = True                               # run-on of the previous page's last note
            if is_note:
                l.kind = "note"
                m = re.match(r"\s*(\d{1,3})\b", l.text)
                if m and int(m.group(1)) == expected:
                    cur = expected
                    notes[cur] = [l]
                    expected += 1
                elif cur is not None:
                    notes[cur].append(l)
                else:
                    rep.add(f"page {l.page + 1}: footnote text with no number before it was dropped: {l.text[:50]!r}")
                    l.kind = "skip"
            elif abs(l.size - body) > 0.3 and l.size < body - 0.7 and (fn_size is None or abs(l.size - fn_size) > 0.3):
                l.kind = "quote"
            elif l.size < body - 0.7 and l.y0 > 0.8 * H:
                l.kind = "skip"
    return notes


def strip_leading_number(spans: list) -> list:
    """Remove the note number at the start of a note's first line (own raised span, or glued to the text)."""
    spans = list(spans)
    while spans and not spans[0].text.strip():
        spans.pop(0)
    if not spans:
        return spans
    first = spans[0]
    m = re.match(r"\s*\d{1,3}\s*", first.text)
    if m:
        rest = first.text[m.end():]
        if rest:
            spans[0] = Span(rest, first.size, first.italic, first.bold, False)
        else:
            spans.pop(0)
    return spans


def render_note(lines: list[Line], rep: Report) -> str:
    chunks = []
    for i, l in enumerate(lines):
        spans = strip_leading_number(l.spans) if i == 0 else list(l.spans)
        chunks.append(render_spans(spans, rep))
    return join_lines(chunks)


# --------------------------------------------------------------------------
# paragraph assembly
# --------------------------------------------------------------------------

@dataclass
class Para:
    kind: str                 # para | quote | heading
    lines: list
    level: int = 0
    text: str = ""
    refs: list = field(default_factory=list)
    page_first: int = 0
    page_last: int = 0


def build_paras(pages, heights, body, rep: Report) -> list[Para]:
    paras: list[Para] = []
    # left margin / right margin of the body text
    xs = [l.x0 for pl in pages for l in pl if l.kind == "body" and abs(l.size - body) <= 0.3]
    x1s = [l.x1 for pl in pages for l in pl if l.kind == "body" and abs(l.size - body) <= 0.3]
    if not xs:
        return paras
    left = Counter(round(x) for x in xs).most_common(1)[0][0]
    right = sorted(x1s)[int(0.9 * len(x1s))]
    pitches = []
    for pl in pages:
        bl = [l for l in pl if l.kind == "body"]
        pitches += [b.y0 - a.y0 for a, b in zip(bl, bl[1:]) if 0 < b.y0 - a.y0 < 2.2 * body]
    pitch = sorted(pitches)[len(pitches) // 2] if pitches else 1.3 * body

    cur: Para | None = None
    prev: Line | None = None
    for pl in pages:
        for l in pl:
            if l.kind not in ("body", "quote"):
                continue
            kind = "quote" if l.kind == "quote" else "para"
            heading = kind == "para" and ((l.all_bold and len(l.text.strip()) < 140) or l.size > body + 0.8)
            if heading:
                kind = "heading"
            new = cur is None or cur.kind != kind
            if not new and prev is not None:
                gap = l.y0 - prev.y0 if l.page == prev.page else None
                indent = l.x0 - left > 0.8 * body and kind == "para"
                prev_t = prev.text.rstrip()
                short_prev = prev.x1 < right - 2.5 * body
                if kind == "heading":
                    new = gap is not None and gap > 1.7 * l.size or (l.size != prev.size)
                elif gap is not None and gap > 1.3 * pitch:
                    new = True
                elif indent and (SENT_END.search(prev_t) or short_prev):
                    new = True
                elif short_prev and SENT_END.search(prev_t) and gap is not None:
                    new = True
                elif l.page != prev.page:
                    # across a page break: continue unless the last line clearly ended a paragraph
                    new = bool(indent) or (bool(SENT_END.search(prev_t)) and short_prev)
            if new:
                cur = Para(kind, [l], page_first=l.page)
                paras.append(cur)
            else:
                cur.lines.append(l)
            cur.page_last = l.page
            prev = l
    # heading levels by (size, bold) rank
    styles = sorted({(round(p.lines[0].size), True) for p in paras if p.kind == "heading"}, reverse=True)
    for p in paras:
        if p.kind == "heading":
            p.level = min(4, 1 + styles.index((round(p.lines[0].size), True)))
    if styles:
        rep.add("headings: " + "; ".join(f"{'#' * (i + 1)} = bold/larger {s[0]}pt" for i, s in enumerate(styles[:4]))
                + " -- check levels and that nothing bold-but-not-a-heading became one")
    return paras


# --------------------------------------------------------------------------
# main conversion
# --------------------------------------------------------------------------

def pdf_to_markdown(path: str) -> tuple[str, Report]:
    if fitz is None:
        sys.exit("PDF ingest needs PyMuPDF:  pip install pymupdf")
    rep = Report()
    doc = fitz.open(path)
    if not any(p.get_text().strip() for p in doc):
        sys.exit("this PDF has no text layer (a scan?) -- OCR it first (e.g. ocrmypdf), then ingest the result")
    heights = [p.rect.height for p in doc]
    pages = extract_lines(doc)
    repair_ligatures(pages, rep)
    body, fn_size = analyse(pages, heights, rep)
    if fn_size is None:
        rep.add("no footnotes were recognised (none, or notes not numbered 1, 2, 3, ... at the page foot)")
    notes = classify(pages, heights, body, fn_size, rep)
    paras = build_paras(pages, heights, body, rep)

    # render paragraph text, collecting note references
    seen_refs: list[int] = []
    for p in paras:
        chunks = []
        for l in p.lines:
            spans = []
            for s in l.spans:
                raised = s.sup or s.size < l.size - 1.5
                spans.append(Span(s.text, s.size, s.italic, s.bold, raised and bool(re.fullmatch(r"\s*\d{1,3}\s*", s.text))))
            chunks.append(render_spans(spans, rep, refs=True) if p.kind != "heading"
                          else render_spans([Span(s.text, s.size, False, False, False) for s in l.spans], rep))
        p.text = join_lines(chunks)
        for m in re.finditer(r"\x00REF(\d+)\x00", p.text):
            n = int(m.group(1))
            p.refs.append(n)
            seen_refs.append(n)
        p.text = re.sub(r"\x00REF(\d+)\x00", r"[^\1]", p.text)
        if p.kind == "heading":
            p.text = re.sub(r"\s+", " ", p.text).strip()

    if seen_refs != sorted(seen_refs) or (seen_refs and seen_refs[0] != 1):
        rep.add("footnote numbers in the text are not in plain sequence -- check the [^n] markers")
    missing = [n for n in seen_refs if n not in notes]
    if missing:
        rep.add("cited in the text but no footnote text found for: " + ", ".join(f"[^{n}]" for n in missing))
    uncited = [n for n in notes if n not in seen_refs]
    if uncited:
        rep.add("note text found but no reference mark in the body for: " + ", ".join(f"[^{n}]" for n in uncited)
                + " (placed at the end)")

    quoted = [p for p in paras if p.kind == "para" and len(p.text.split()) >= 40
              and re.match(r'["\'(]', p.text) and re.search(r'["\'][)\]]*$', p.text.rstrip(". "))]
    if quoted:
        rep.add(f"{len(quoted)} paragraph(s) begin and end in quotation marks and may be block quotes (not marked as "
                "such): " + "; ".join(f'"{p.text[1:40]}..."' for p in quoted[:4]))

    # merge paragraphs split by a page break (previous ends mid-sentence, next is not indented/heading)
    out: list[str] = []
    placed: set[int] = set()

    def defs_for(refs):
        block = []
        for n in refs:
            if n in notes and n not in placed:
                placed.add(n)
                block.append(f"[^{n}]: {render_note(notes[n], rep)}")
        return "\n".join(block)

    for p in paras:
        if p.kind == "heading":
            out.append("#" * p.level + " " + p.text)
        elif p.kind == "quote":
            out.append("> " + p.text)
        else:
            out.append(p.text)
        d = defs_for(p.refs)
        if d:
            out.append(d)
    leftover = [n for n in notes if n not in placed]
    if leftover:
        out.append("<!-- footnotes with no reference mark in the text: -->\n" + defs_for(leftover))

    md = "\n\n".join(out) + "\n"
    md = unicodedata.normalize("NFC", md)
    return md, rep


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    md, rep = pdf_to_markdown(a.pdf)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(md)
    else:
        sys.stdout.write(md)
    for n in rep.notes:
        print("  note:", n, file=sys.stderr)


if __name__ == "__main__":
    main()
