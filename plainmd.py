"""plainmd.py --- Markdown as the words a reader sees, for the popups, lists and search hits that show plain text.

    plain(md)                 one line of text (typed --- stays, since the words may go back into a file)
    blocks(md, labels)        [{"h": heading level or 0, "t": text}], one per heading, paragraph, list item or verse block
    marked(md, words, labels) the same with "r": [[text, 1 where the words are], ...]; words: "A … B" is A through B
    found(words, md)          whether the words are in the text, whatever markup, note marks or comments sit inside them

Left out: HTML comments (REVIEW threads), note marks and note texts, another edition's page and line marks, div fences,
raw LaTeX, attributes. An open suggestion shows the old wording (the text until it is accepted), as in a paper's outline.
Citations show as (Author year) with labels (richapi.labels_for), else as (key).
"""
from __future__ import annotations

import html
import re
import unicodedata
from functools import lru_cache

import critic
from texchars import dashes

C0, C1, BR = "\ue100", "\ue101", "\ue102"          # around a citation (not part of the words); a line break to keep
_ESC = 0xE000                                      # \[ is kept apart as chr(_ESC + ord("[")) until the markup is gone

_ED = re.compile(r"[ \t]*\[[^\]\[\n]+\]\{\.ed\}(?=\s|$)|\[[^\]\[\n]+\]\{\.ed\}")
_DEF = re.compile(r"^ {0,3}\[\^[^\]\s]+\]:")
_HEAD = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_ITEM = re.compile(r"^\s*(?:([-*+])|\(?(?:\d+|[a-z]|#)[.)]|\(@[\w-]*\))\s+")
_GROUP = re.compile(r"\[([^\[\]]*(?<![\w])-?@[\w{][^\[\]]*)\](?![({])")
_KEY = re.compile(r"(?<![\w@])-?@(?:\{([^}\s]+)\}|([A-Za-z0-9_](?:[\w:.#$%&\-+?<>~/]*[\w/])?))")
_BOLD = re.compile(r"\A\*\*(?!\s)((?:[^*]|\*(?!\*))+)\*\*\Z")


def _citations(t: str, labels: dict) -> str:
    def key(m: re.Match) -> str:
        k = m.group(1) or m.group(2)
        return labels.get(k, k)
    t = _GROUP.sub(lambda m: C0 + "(" + _KEY.sub(key, m.group(1)).strip() + ")" + C1, t)
    return _KEY.sub(key, t)


def _inline(t: str, labels: dict, typo: bool) -> str:
    """One block's text without its inline markup; spaces are tidied, BR is a line break."""
    t = re.sub(r"`[^`\n]*`\{=[^}\n]*\}", "", t)                       # raw LaTeX or HTML
    t = _ED.sub("", t)
    t = re.sub(r"\[\^[^\]\s]+\]", "", t)                             # note marks
    t = re.sub(r"\^\[(?:[^\[\]]|\[[^\[\]]*\])*\]", "", t)              # a note written in place: ^[...]
    t = re.sub(r"<(https?://[^>\s]+)>", r"\1", t)
    t = re.sub(r"</?[A-Za-z][^<>\n]*>", "", t)
    for _ in range(4):                                               # innermost first: *[a [b]{.x}](#c)*
        n = re.sub(r"!?\[([^\[\]]*)\](?:\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)|\{[^{}\n]*\})", r"\1", t)
        if n == t:
            break
        t = n
    t = _citations(t, labels)
    t = re.sub(r"\\[A-Za-z]+\*?(?:\{[^{}]*\})*", "", t)               # a LaTeX command
    t = t.replace("`", "")
    t = re.sub(r"==(?=\S)(.+?)==", r"\1", t, flags=re.S)
    t = re.sub(r"~~(?=\S)(.+?)~~|(?<!~)~([^\s~]+)~(?!~)|\^([^\s^]+)\^", lambda m: m.group(1) or m.group(2) or m.group(3), t, flags=re.S)
    t = re.sub(r"(?<!\s)\*+|\*+(?!\s)", "", t)
    t = re.sub(r"(?<!\w)_+(?=\S)|(?<=\S)_+(?!\w)", "", t)
    t = html.unescape(t)
    t = dashes(t) if typo else t
    t = re.sub("[\ue000-\ue07f]", lambda m: chr(ord(m.group(0)) - _ESC), t)
    t = re.sub(r"[^\S\n]+", " ", t.replace("\n", " "))
    return re.sub(rf"\s*{BR}\s*", "\n", t).strip()


def _split(md: str) -> list[tuple[int, str]]:
    """(heading level or 0, Markdown) of each block."""
    s = (md or "").replace("\r\n", "\n")
    s = re.sub(r"[ \t]*<!--.*?-->(?=\s|[.,;:·!?)\]»”]|$)|<!--.*?-->", "", s, flags=re.S)
    if "{" in s:
        s = re.sub(r"\{>>.*?<<\}", "", critic.decide_all(critic.split_paragraphs(s), False), flags=re.S)
        s = re.sub(r"\{==(.*?)==\}", r"\1", s, flags=re.S)
        s = re.sub(r"(?ms)^```+[ \t]*\{=[^}\n]*\}.*?^```+[ \t]*$", "", s)
    s = re.sub(r"(?:\\| {2,})\n(?=[ \t]*\S)", BR, s)                  # a line break kept on purpose
    s = re.sub(r"\\([!-/:-@\[-`{-~ ])", lambda m: " " if m.group(1) == " " else chr(_ESC + ord(m.group(1))), s)
    out: list[tuple[int, str]] = []
    cur: list[str] = []
    note = verse = False
    items = False                                                    # inside a list: each marker begins a block

    def flush() -> None:
        nonlocal verse
        if cur:
            out.append((0, (BR if verse else "\n").join(cur)))
            cur.clear()
        verse = False

    blank = True
    for ln in s.split("\n"):
        if not ln.strip():
            flush()
            blank = True
            continue
        if _DEF.match(ln):
            flush()
            note, blank = True, False
            continue
        if note:
            if not blank or re.match(r"(?: {4}|\t)", ln):             # the note goes on, also over an indented paragraph
                blank = False
                continue
            note = False
        if blank and ln[:1].strip() and not _ITEM.match(ln):
            items = False
        ln = re.sub(r"^\s*(?:>[ \t]?)+", "", ln)
        h = _HEAD.match(ln)
        if h or re.match(r"\s*:{3,}|\s*```|\s*([-*_])(?:[ \t]*\1){2,}[ \t]*$|\s*\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)+\|?[ \t]*$", ln):
            flush()
            if h and h.group(2):
                out.append((len(h.group(1)), re.sub(r"(?:[ \t]+#+)?(?:[ \t]*\{[^{}\n]*\})?$", "", h.group(2))))
            blank = True
            continue
        m = _ITEM.match(ln)
        if m and (blank or items):
            flush()
            items = True
            if m.group(1):
                ln = "• " + ln[m.end():]
        elif re.match(r"\s*\|", ln):
            if ln.rstrip().endswith("|") and ln.count("|") > 1:       # a table's row
                ln = "   ".join(c.strip() for c in ln.strip().strip("|").split("|"))
            else:
                ln = re.sub(r"^\s*\|[ \t]?", "", ln)
            verse = True
        cur.append(ln)
        blank = False
    flush()
    return out


@lru_cache(maxsize=512)
def _draw(md: str, labels: tuple, typo: bool) -> tuple[tuple[int, str], ...]:
    lab, out = dict(labels), []
    for i, (h, t) in enumerate(_split(md)):
        if i == 0 and not h and (m := _BOLD.match(t.strip())):         # a bold line on its own is a section's title
            h, t = 3, m.group(1)
        t = _inline(t, lab, typo)
        if t.replace(C0, "").replace(C1, ""):
            out.append((h, t))
    return tuple(out)


def _blocks(md: str, labels: dict | None, typo: bool = True) -> tuple[tuple[int, str], ...]:
    return _draw(md or "", tuple(sorted((labels or {}).items())), typo)


def _out(t: str) -> str:
    return t.replace(C0, "").replace(C1, "")


def blocks(md: str, labels: dict | None = None) -> list[dict]:
    return [{"h": h, "t": _out(t)} for h, t in _blocks(md, labels)]


def plain(md: str) -> str:
    return re.sub(r"\s+", " ", " ".join(_out(t) for _, t in _blocks(md, None, False))).strip()


# ------------------------------------------------------------------ finding words
_SAME = {"’": "'", "‘": "'", "ʼ": "'", "᾽": "'", "᾿": "'", "“": '"', "”": '"', "\u00ad": "", "\u200b": ""}


def _fold(bl) -> tuple[str, list[tuple[int, int]]]:
    """The blocks as one lowercase line with single spaces and plain quotes, without citations; and where each of its
    characters comes from: (block, position)."""
    chars, at = [], []

    def add(c: str, i: int, j: int) -> None:
        if c.isspace():
            if not chars or chars[-1] == " ":
                return
            c = " "
        for x in _SAME.get(c, c).lower():
            chars.append(x)
            at.append((i, j))
    for i, (_, t) in enumerate(bl):
        cite = False
        for j, c in enumerate(t):
            if c in (C0, C1):
                cite = c == C0
            elif not cite:
                add(c, i, j)
        add(" ", i, len(t))
    return "".join(chars), at


def _nfc(md: str) -> str:
    return unicodedata.normalize("NFC", md or "")


def _find(words: str, bl) -> tuple[tuple[int, int], tuple[int, int]] | None | bool:
    """First and last place of the words in the blocks; True when there are no words to look for, None when not there."""
    parts = [p for x in re.split(r"\.\.\.|…", _nfc(words)) if (p := _fold(_blocks(x, None))[0].strip())]
    if not parts:
        return True
    hay, at = _fold(bl)
    first, i = None, 0
    for p in parts:
        k = hay.find(p, i)
        if k < 0:
            return None
        first, i = k if first is None else first, k + len(p)
    return at[first], at[i - 1]


def found(words: str, md: str) -> bool:
    return bool(_find(words, _blocks(_nfc(md), None)))


def marked(md: str, words: str = "", labels: dict | None = None) -> list[dict]:
    bl = _blocks(_nfc(md), labels)
    hit = _find(words, bl)
    out = []
    for i, (h, t) in enumerate(bl):
        runs = [[t, 0]]
        if isinstance(hit, tuple) and hit[0][0] <= i <= hit[1][0]:
            a = hit[0][1] if i == hit[0][0] else 0
            b = hit[1][1] + 1 if i == hit[1][0] else len(t)
            runs = [[t[:a], 0], [t[a:b], 1], [t[b:], 0]]
        runs = [[_out(x), m] for x, m in runs if _out(x)]
        out.append({"h": h, "t": _out(t), "r": runs})
    return out
