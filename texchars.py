"""texchars.py --- BibLaTeX text to plain Unicode, for what the app shows (citation labels, search hits, lists).

    to_unicode(r"Lind{\'e}n, G{\"o}ran")  -> "Lindén, Göran"
    to_unicode(r"\emph{The {{Philosophy}}} --- 2016")  -> "The Philosophy — 2016"

Accent commands in every usual spelling ({\'e}, \'{e}, \'e, \' e), letters such as \o \ss \aa \l, escaped specials
(\& \% \$ \# \_), dashes (-- ---) and ~ are turned into their characters; formatting commands (\emph{..}, \textit{..})
keep their text; case-protecting braces are dropped. Only for display: the .bib file itself is never rewritten here.
"""
from __future__ import annotations

import re
import unicodedata

# accent command -> combining character
ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "=": "\u0304", ".": "\u0307",
           "u": "\u0306", "v": "\u030C", "H": "\u030B", "c": "\u0327", "k": "\u0328", "r": "\u030A", "d": "\u0323",
           "b": "\u0331"}
LETTERS = {"aa": "å", "AA": "Å", "o": "ø", "O": "Ø", "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "l": "ł",
           "L": "Ł", "i": "ı", "j": "ȷ", "dh": "ð", "DH": "Ð", "th": "þ", "TH": "Þ", "ng": "ŋ", "NG": "Ŋ",
           "textendash": "–", "textemdash": "—", "ldots": "…", "dots": "…", "textellipsis": "…", "S": "§",
           "textquoteleft": "‘", "textquoteright": "’", "textquotedblleft": "“", "textquotedblright": "”",
           "guillemotleft": "«", "guillemotright": "»", "textasciitilde": "~", "textbackslash": "\\", "P": "¶",
           "copyright": "©", "textregistered": "®", "dag": "†", "ddag": "‡", "textdegree": "°"}
SPECIAL = set("&%$#_{}")
_LETTER_ACCENT = re.compile(r"\\([uvHckrdb])(?:\s+|(?=\{))")


_DASHES = re.compile(r"(?<![-!{])(-{2,3})(?![-}>]|&gt;)")


def dashes(t: str) -> str:
    """Typed dashes as they print, for text the app shows (titles, comments, snippets): --- an em dash, -- an en dash.
    The files keep the hyphens. The marks of comments and suggestions (<!-- -->, {-- --}) and longer rows of hyphens stay."""
    return _DASHES.sub(lambda m: "\u2014" if len(m.group(1)) == 3 else "\u2013", t or "")


def _accent(cmd: str, base: str) -> str:
    if base in ("\\i", "ı"):
        base = "i"
    if base in ("\\j", "ȷ"):
        base = "j"
    return unicodedata.normalize("NFC", base + ACCENTS[cmd])


def to_unicode(s: str) -> str:
    if not s:
        return ""
    t = s
    # \'{e}  {\'e}  \'e  \' e  \'{\i}  \c{c}  \c c
    t = re.sub(r"\{\\([`'^\"~=.uvHckrdb])\s*\{?(\\[ij]|[A-Za-z])\}?\}", lambda m: _accent(m.group(1), m.group(2)), t)
    t = re.sub(r"\\([`'^\"~=.])\s*\{(\\[ij]|[A-Za-z])\}", lambda m: _accent(m.group(1), m.group(2)), t)
    t = re.sub(r"\\([`'^\"~=.])\s*(\\[ij](?![A-Za-z])|[A-Za-z])", lambda m: _accent(m.group(1), m.group(2)), t)
    t = re.sub(r"\\([uvHckrdb])\s*\{(\\[ij]|[A-Za-z])\}", lambda m: _accent(m.group(1), m.group(2)), t)
    t = re.sub(r"\\([uvHckrdb])\s+([A-Za-z])", lambda m: _accent(m.group(1), m.group(2)), t)
    # named letters and symbols: {\o}, \o{}, \ss, \textendash
    names = "|".join(sorted(map(re.escape, LETTERS), key=len, reverse=True))
    t = re.sub(r"\{\\(" + names + r")\}", lambda m: LETTERS[m.group(1)], t)
    t = re.sub(r"\\(" + names + r")(?![A-Za-z])(?:\{\}|\s?)", lambda m: LETTERS[m.group(1)], t)
    t = re.sub(r"\\([&%$#_{}])", lambda m: "\x00" + m.group(1), t)        # escaped specials survive the brace removal
    t = re.sub(r"\\[,;:! ]", " ", t)
    t = t.replace("---", "—").replace("--", "–").replace("~", "\u00a0")
    t = re.sub(r"\\[a-zA-Z]+\*?\s*", "", t)                                # \emph{..} keeps its text
    t = t.replace("{", "").replace("}", "").replace("\x00", "")
    return " ".join(t.split()) if "\n" in t or "  " in t else t.strip()
