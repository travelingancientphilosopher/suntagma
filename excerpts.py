"""excerpts.py --- a passage of a chapter as the page prints it, for the cards of "To do and comments" and the to-do lines.

    T = Text(root, raw)                    a chapter's text: its note numbers and the names of the cited works
    T.around(body, a, b, n)                (HTML, where) of the words around body[a:b], the hit marked; n: the block's index
    T.words(body, a, b, before, after)     the same as plain text
    T.place(n, words)                      "Note 4" when the words are in a note of block n, else ""
    line(md, T)                            a comment's line or anchor as HTML

An excerpt stays inside its own paragraph, list item or note, is cut between words and never inside a citation. Notes show
their number as the Text view counts them, citations (Author year), quotes and dashes as printed. Suggestions show the old
wording, as in plainmd.py (whose words carry no formatting; use that one for popups and search).
"""
from __future__ import annotations

import html
import re
from pathlib import Path

import critic
import plainmd as PM
import reviewunits as RU
import richapi as RA
from texchars import dashes

# Invisible marks put into the text while its Markdown is taken away: (on, off) of each look. HIT is the outermost.
_TAGS = {"hit": "mark class=hit", "hl": "mark class=hl", "b": "b", "i": "i", "s": "s", "cite": "span class=cite", "note": "sup",
         "sup": "sup class=x", "sub": "sub"}
_ON = {k: chr(0xE110 + 2 * i) for i, k in enumerate(_TAGS)}
_OFF = {k: chr(0xE111 + 2 * i) for i, k in enumerate(_TAGS)}
_LOOK = {c: (k, on) for on, d in ((True, _ON), (False, _OFF)) for k, c in d.items()}
_MARKS = "".join(_LOOK)
_H0, _H1 = _ON["hit"], _OFF["hit"]
_WHOLE = ("cite", "note")                                   # never cut in two

_INLINE_NOTE = re.compile(r"(?<!\\)\^\[((?:[^\[\]]|\[[^\[\]]*\])*)\]")
_REF = re.compile(r"(?<!\\)\[\^([^\]\s]+)\](?!:)")
_DEF = re.compile(r"(?m)^[ \t]{0,3}\[\^([^\]\s]+)\]:[ \t]*")
_START = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t].*\n|\n[ \t]*\n")
_ITEM = re.compile(r"(?m)^[ \t]*(?:[-*+]|\(?(?:\d+|[a-z]|#)[.)])[ \t]+")
_BORDER = re.compile(r"^\s*(?:[+|][-=:+|\s]*|:{3,}.*)$")
_COMMENT = re.compile(r"[ \t]*<!--.*?-->", re.S)
_LOC = re.compile(r"(?<![\w@])(-?)@(?:\{([^}\s]+)\}|([A-Za-z0-9_](?:[\w:.#$%&\-+?<>~/]*[\w/])?))(?:[ \t]+\[([^\[\]@^]+)\])?")
_YEAR = re.compile(r"(.*\S)\s+(\S*\d{4}\S*)")


def _put(k: str, t: str) -> str:
    return _ON[k] + t + _OFF[k]


_LABELS: dict = {}


def labels(root: Path) -> dict[str, str]:
    """{citation key: "Author year"} of the whole bibliography, read again only when the file changed."""
    import reader as RD
    name = RD._yaml_value(Path(root), "bibliography")
    p = Path(root) / name if name else None
    try:
        st = p.stat()
    except (OSError, AttributeError):
        return {}
    k = (st.st_mtime_ns, st.st_size)
    if _LABELS.get(str(p), (None,))[0] != k:
        _LABELS[str(p)] = (k, {e["key"]: RA.short_label(e) for e in RA._bib_entries(Path(root))})
    return _LABELS[str(p)][1]


def note_numbers(B: list) -> tuple[dict[str, int], dict[tuple[int, int], int]]:
    """({note name: number}, {(block, place): number of a note written in place, ^[..]}), counted as pandoc prints them:
    in the order of the marks; a mark without a note prints as typed and does not count."""
    import checks as CK
    defined = set(RA.def_spans(B))
    blank = lambda m: " " * len(m.group(0))  # noqa: E731
    byname, inplace, n = {}, {}, 0
    for i, body in CK._prose_blocks(B):
        t = _COMMENT.sub(blank, body)
        d = _DEF.search(t)
        t = t[:d.start()] if d else t
        for m in re.finditer(_INLINE_NOTE.pattern + "|" + _REF.pattern, t):
            if m.group(2) is None:
                n += 1
                inplace[(i, m.start())] = n
            elif m.group(2) in defined:
                n += 1
                byname.setdefault(m.group(2), n)
    return byname, inplace


# ------------------------------------------------------------------ Markdown -> marked text

def _cited(t: str, lab: dict) -> str:
    def name(m: re.Match, inside: bool) -> str:
        k = m.group(2) or m.group(3)
        if k not in lab and not inside:                      # @Anna in a comment, or a work not in the bibliography
            return m.group(0)
        y = _YEAR.fullmatch(lab.get(k, k))
        loc = f", {m.group(4)}" if m.group(4) else ""
        if inside:
            return (y.group(2) if y and m.group(1) else lab.get(k, k)) + (f" [{m.group(4)}]" if m.group(4) else "")
        if not y:
            return lab[k] + (f" ({m.group(4)})" if m.group(4) else "")
        return _put("cite", ("" if m.group(1) else y.group(1) + " ") + f"({y.group(2)}{loc})")
    out, at = [], 0
    for g in PM._GROUP.finditer(t):
        out += [_LOC.sub(lambda m: name(m, False), t[at:g.start()]), _put("cite", "(" + _LOC.sub(lambda m: name(m, True), g.group(1)).strip() + ")")]
        at = g.end()
    return "".join(out) + _LOC.sub(lambda m: name(m, False), t[at:])


def _italic(m: re.Match) -> str:
    """Italics; inside them, italics already found stand upright, as in print."""
    return _put("i", re.sub(f"[{_ON['i']}{_OFF['i']}]", lambda x: _OFF["i"] if x.group(0) == _ON["i"] else _ON["i"], m.group(1)))


def quotes(t: str) -> str:
    """Straight quotes as they print, by the same rule as richedit.js: opening after a space, a bracket or a dash."""
    out, prev = [], ""
    for c in t:
        if c in _LOOK:
            out.append(c)
            continue
        if c in "'\"":
            open_ = not prev or bool(re.match(r"[\s(\[{\u2014\u2013/\u2018\u201c-]", prev))
            c = ("\u2018" if open_ else "\u2019") if c == "'" else ("\u201c" if open_ else "\u201d")
        out.append(c)
        prev = c
    return "".join(out)


def _strip(t: str, pat: str, new=lambda m: "", flags=re.S) -> str:
    """Take pat out, except where the hit is in it."""
    return re.sub(pat, lambda m: m.group(0) if _H0 in m.group(0) or _H1 in m.group(0) else new(m), t, flags=flags)


def _draw(t: str, lab: dict) -> str:
    """One paragraph's Markdown (with marks already in it) as one line of marked text."""
    t = _strip(t, r"[ \t]*<!--.*?-->")
    t = re.sub(r"<!--|-->", "", t)
    if "{" in t:
        t = _strip(t, r"\{>>.*?<<\}")
        for yes in (False, True):                            # the old wording, unless the hit is in the new
            s = critic.decide_all(t, yes)
            if _H0 not in t or (_H0 in s and _H1 in s):
                t = s
                break
        t = re.sub(rf"\{{({_H0}.*?{_H1})\}}", r"\1", t, flags=re.S)
        t = re.sub(r"\{(?:\+\+|--|~~|>>|==)|(?:\+\+|--|~~|<<|==)\}", "", t)
    rows = []
    for ln in t.split("\n"):
        bare = ln.strip(_MARKS + " \t")
        if _BORDER.match(ln) and _H0 not in ln and _H1 not in ln:
            continue
        ln = re.sub(r"^\s*(?:>[ \t]?)+", "", ln)
        if bare.startswith("|"):
            if bare.endswith("|") and len(bare) > 1:
                ln = " · ".join(c.strip() for c in ln.strip().strip("|").split("|") if c.strip(_MARKS + " \t"))
            else:                                            # a line of verse
                ln = ("/ " if rows else "") + ln.replace("|", "", 1).strip()
        rows.append(re.sub(r"\\$", "", ln))
    t = "\n".join(rows)
    t = re.sub(r"^[ \t]{0,3}#{1,6}[ \t]+(.*?)[ \t]*#*[ \t]*(?:\{[^{}\n]*\})?[ \t]*$", r"\1", t.strip("\n"))
    t = re.sub(r"\\([!-/:-@\[-`{-~ ])", lambda m: "\u00a0" if m.group(1) == " " else chr(PM._ESC + ord(m.group(1))), t)
    t = re.sub(r"`[^`\n]*`\{=[^}\n]*\}", "", t)
    t = PM._ED.sub("", t)
    t = re.sub(r"<(https?://[^>\s]+)>", r"\1", t)
    t = re.sub(r"</?[A-Za-z][^<>\n]*>", "", t)
    for _ in range(4):                                       # links and spans keep their words, innermost first
        n = re.sub(r"!?\[([^\[\]]*)\](?:\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)|\{[^{}\n]*\})", r"\1", t)
        if n == t:
            break
        t = n
    t = _cited(re.sub(r"\s+", lambda m: "\u00a0" if m.group(0) == "\u00a0" else " ", t), lab)
    t = re.sub(r"\\[A-Za-z]+\*?(?:\{[^{}]*\})*", "", t)
    t = re.sub(r"==(?=\S)(.+?)(?<=\S)==", lambda m: _put("hl", m.group(1)), t)
    t = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", lambda m: _put("s", m.group(1)), t)
    t = re.sub(r"\*\*(?=[^\s*])(.+?)(?<=\S)\*\*(?!\*(?!\*))", lambda m: _put("b", m.group(1)), t)
    for _ in range(2):
        t = re.sub(r"\*(?=\S)([^*]+?)(?<=\S)\*", _italic, t)
    t = re.sub(r"(?<![\w_])__(?=\S)(.+?)(?<=\S)__(?!\w)", lambda m: _put("b", m.group(1)), t)
    t = re.sub(r"(?<![\w_])_(?=\S)([^_]+?)(?<=\S)_(?!\w)", _italic, t)
    t = re.sub(r"(?<!~)~([^\s~]+)~(?!~)", lambda m: _put("sub", m.group(1)), t)
    t = re.sub(r"\^([^\s^\[\]]+)\^", lambda m: _put("sup", m.group(1)), t)
    t = html.unescape(t.replace("`", ""))
    t = quotes(dashes(t)).replace("...", "…")
    t = re.sub("[\ue000-\ue07f]", lambda m: chr(ord(m.group(0)) - PM._ESC), t)
    return re.sub(r"[ \t\n]+", " ", t).strip()


# ------------------------------------------------------------------ cutting

def _cut(t: str, before: int, after: int) -> tuple[list, bool, bool]:
    """([(character, its looks)], cut at the start, cut at the end): the hit with some words on each side."""
    on, vis = set(), []
    for c in t:
        if c in _LOOK:
            k, yes = _LOOK[c]
            (on.add if yes else on.discard)(k)
        else:
            vis.append((c, frozenset(on)))
    hit = [i for i, (_, s) in enumerate(vis) if "hit" in s]
    a, b = (hit[0], hit[-1] + 1) if hit else (0, 0)
    lo, hi = max(0, a - before), min(len(vis), b + after)
    gap = lambda i: vis[i][0] == " " and not any(k in vis[i][1] for k in _WHOLE)  # noqa: E731
    if lo <= 20 and before:                                  # a few words are not worth an ellipsis
        lo = 0
    elif lo:
        lo = next((i + 1 for i in range(lo - 1, a) if gap(i)), a)
    if len(vis) - hi <= 20 and after:
        hi = len(vis)
    elif hi < len(vis):
        hi = next((i for i in range(hi, b - 1, -1) if gap(i)), next((i for i in range(hi, len(vis)) if gap(i)), len(vis)))
    return vis[lo:hi], lo > 0, hi < len(vis)


def _html(vis: list) -> str:
    out, open_ = [], []
    order = list(_TAGS)
    for c, s in vis + [("", frozenset())]:
        want = [k for k in order if k in s]
        if want != open_:
            n = next((i for i, (x, y) in enumerate(zip(want, open_)) if x != y), min(len(want), len(open_)))
            out += [f"</{_TAGS[k].split()[0]}>" for k in reversed(open_[n:])] + [f"<{_TAGS[k]}>" for k in want[n:]]
            open_ = want
        out.append(html.escape(c, quote=False))
    return "".join(out)


# ------------------------------------------------------------------ a chapter

class Text:
    def __init__(self, root: Path | None, raw: str = "", B: list | None = None):
        self.root, self.raw, self._B, self._n, self._lab = root, raw, B, None, None

    @property
    def B(self) -> list:
        if self._B is None:
            self._B = RU.parse_blocks(self.raw)
        return self._B

    @property
    def numbers(self):
        if self._n is None:
            self._n = note_numbers(self.B) if "^" in self.raw or self._B else ({}, {})
        return self._n

    @property
    def lab(self) -> dict:
        if self._lab is None:
            self._lab = labels(self.root) if self.root else {}
        return self._lab

    def name(self, key: str) -> str:
        """What a note is called on a card."""
        n = self.numbers[0].get(key)
        return f"Note {n}" if n else "A note without a mark in the text"

    def _segment(self, body: str, a: int, b: int, n: int) -> tuple[int, int, str]:
        """The paragraph, list item or note around body[a:b]: its start and end, and where it is ("Note 4" or "")."""
        for m in _INLINE_NOTE.finditer(body):
            if m.start(1) <= a and b <= m.end(1):
                k = self.numbers[1].get((n, m.start()))
                return m.start(1), m.end(1), f"Note {k}" if k else "In a note"
        cuts = [(m.start(), m.end(), m.group(1)) for m in _DEF.finditer(body)] + [(m.end(), m.end(), "") for m in _START.finditer(body)]
        if _ITEM.match(body):
            cuts += [(m.start(), m.end(), "") for m in _ITEM.finditer(body)]
        cuts.sort()
        s, key = 0, ""
        for _, e, k in cuts:
            if e <= a:
                s, key = e, k or key
        e = min((x for x, _, _ in cuts if x >= b and x > s), default=len(body))
        if not key and n >= 0 and re.match(r"(?: {4}|\t)", body):       # a note's second paragraph
            j = n - 1
            while j >= 0 and re.match(r"(?: {4}|\t)|<!--|\s*$", self.B[j].body):
                j -= 1
            ks = _DEF.findall(self.B[j].body) if j >= 0 else []
            key = ks[-1] if ks else ""
        return s, e, self.name(key) if key else ""

    def _marked(self, body: str, a: int, b: int, s: int, e: int, n: int) -> str:
        """body[s:e] drawn, with the hit marked and the note marks as numbers."""
        put = []
        inner = body[a:b]
        eq = 2 if len(inner) > 4 and inner.startswith("==") and inner.endswith("==") else 0
        if b > a:
            put += [(a, a + eq, _H0, 1), (b - eq, b, _H1, 0)]
        raw_hit = _REF.fullmatch(inner) or inner == "=="       # a mark that is itself the mistake is shown as typed
        for m in _INLINE_NOTE.finditer(body, s, e):
            k = self.numbers[1].get((n, m.start()))
            if not (m.start() < b and a < m.end()):
                put.append((m.start(), m.end(), _put("note", str(k)) if k else "", 0))
        spans = [(x, y) for x, y, _, _ in put if y - x > 2]
        for m in _REF.finditer(body, s, e):
            if raw_hit and m.start() == a or any(x <= m.start() < y for x, y in spans):
                continue
            k = self.numbers[0].get(m.group(1))
            put.append((m.start(), m.end(), _put("note", str(k)) if k else "", 0))
        if raw_hit:
            put.append((a, b, "".join(chr(PM._ESC + ord(c)) if ord(c) < 128 and not c.isalnum() else c for c in inner), 0.5))
        out, at = [], s
        # at one place the hit opens first and closes last
        for x, y, new, _ in sorted(put, key=lambda p: (p[0], p[1], -p[3])):
            if x < at and y > at:
                continue
            out += [body[at:x], new]
            at = max(at, y)
        return _draw(self.see_notes("".join(out) + body[at:e]), self.lab)

    def see_notes(self, t: str) -> str:
        """`note [xxx](#fn-key)`: the number of that note, as it prints."""
        if "#fn-" not in t:
            return t
        import reader as RD
        return RD._FNREF.sub(lambda m: str(self.numbers[0].get(m.group(1) or m.group(2)) or m.group(0)), t)

    def _cutout(self, body, a, b, n, before, after):
        s, e, where = self._segment(body, a, b, n)
        return (*_cut(self._marked(body, a, b, s, e, n), before, after), where)

    def around(self, body: str, a: int, b: int, n: int = -1, before: int = 170, after: int = 170) -> tuple[str, str]:
        vis, l, r, where = self._cutout(body, a, b, n, before, after)
        return ("… " if l else "") + _html(vis).strip() + (" …" if r else ""), where

    def words(self, body: str, a: int, b: int, n: int = -1, before: int = 0, after: int = 90) -> tuple[str, str]:
        """Plain text, note numbers left out; with before=0 it begins at the hit."""
        vis, l, r, where = self._cutout(body, a, b, n, before, after)
        t = "".join(c for c, s in vis if "note" not in s)
        return ("… " if l and before else "") + t.strip() + (" …" if r and after else ""), where

    def place(self, n: int, words: str) -> str:
        """"Note 4" when the words are in a note of block n, else ""."""
        body = self.B[n].body
        ds = list(_DEF.finditer(body))
        for i, d in enumerate(ds):
            if PM.found(words, body[d.end():ds[i + 1].start() if i + 1 < len(ds) else len(body)]):
                return self._segment(body, d.end(), d.end(), n)[2]
        return self._segment(body, 0, 0, n)[2] if not ds and re.match(r"(?: {4}|\t)", body) and PM.found(words, body) else ""


def line(md: str, T: Text) -> str:
    """A comment's own words, or the words it is anchored to: drawn, not cut. Line breaks are the caller's."""
    t = _REF.sub(lambda m: _put("note", str(T.numbers[0][m.group(1)])) if m.group(1) in T.numbers[0] else "", T.see_notes(md))
    return _html(_cut(_draw(t, T.lab), 0, 10 ** 6)[0])


def comment_words(md: str, T: Text, n: int = 80) -> str:
    """A comment's words on one line of plain text, cut between words."""
    return T.words(re.sub(r"\s*\n\s*", " ", md), 0, 0, -1, 0, n)[0]
