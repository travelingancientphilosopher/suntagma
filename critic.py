"""CriticMarkup suggestions in a chapter: {++added++}, {--deleted--}, {~~old~>new~~}.

A suggestion may be followed at once by its signature, a CriticMarkup comment that starts with @:
{++new words++}{>>@Nora Halvorsen 2026-12-05<<}. Plain {>>comments<<} and {==highlights==} are left alone.

suggestions(md)          -> [{i, kind, old, new, author, date, start, end}] in file order
decide(md, i, accept)    -> the text with suggestion i accepted or rejected
decide_all(md, accept)   -> every suggestion accepted or rejected
to_spans(md)             -> the same text with each suggestion as pandoc spans, for drawing it ([x]{.tracked-ins ...})
split_paragraphs(md)     -> an addition or deletion that runs over several paragraphs, as one per paragraph

A plain comment right after a suggestion (or after its signature) belongs to it: {++new++}{>>why<<} -- its "note".
"""
from __future__ import annotations

import re

# one suggestion, and the signature right after it
SUG = re.compile(r"\{(\+\+)(?P<add>.*?)\+\+\}|\{(--)(?P<dele>.*?)--\}|\{(~~)(?P<old>.*?)~>(?P<new>.*?)~~\}", re.S)
SIG = re.compile(r"\{>>@\s*(?P<who>.*?)\s*(?P<date>\d{4}-\d{2}-\d{2})?\s*<<\}")
NOTE = re.compile(r"\{>>(?!@)(?P<note>.*?)<<\}", re.S)


def _in_code(md: str) -> list[tuple[int, int]]:
    """Spans of the text where markup means nothing: code and HTML comments (REVIEW threads)."""
    out = []
    for m in re.finditer(r"<!--.*?-->|```.*?```|`[^`\n]+`", md, re.S):
        out.append((m.start(), m.end()))
    return out


def suggestions(md: str) -> list[dict]:
    skip = _in_code(md)
    out = []
    for m in SUG.finditer(md):
        if any(a <= m.start() < b for a, b in skip):
            continue
        end = m.end()
        who = date = ""
        s = SIG.match(md, end)
        if s:
            who, date, end = s.group("who") or "", s.group("date") or "", s.end()
        note = ""
        n = NOTE.match(md, end + len(md[end:]) - len(md[end:].lstrip(" \t")))
        if n:
            note, end = n.group("note").strip(), n.end()
        if m.group("add") is not None:
            kind, old, new = "ins", "", m.group("add")
        elif m.group("dele") is not None:
            kind, old, new = "del", m.group("dele"), ""
        else:
            kind, old, new = "sub", m.group("old"), m.group("new")
        out.append({"i": len(out), "kind": kind, "old": old, "new": new, "author": who, "date": date,
                    "note": note, "start": m.start(), "end": end})
    return out


def decide(md: str, i: int, accept: bool) -> str:
    for s in suggestions(md):
        if s["i"] == i:
            keep = s["new"] if accept else s["old"]
            return md[:s["start"]] + keep + md[s["end"]:]
    raise KeyError(i)


def settle_gone(before: str, after: str) -> str:
    """The older text for a comparison: a suggestion (or plain comment) it has that the newer text no longer has
    was accepted or rejected since; it stands as the words it suggested a change to, so the comparison shows the
    words that changed rather than the markup around them. Suggestions still open in both are kept."""
    before, after = split_paragraphs(before), split_paragraphs(after)
    out, at = [], 0
    for s in suggestions(before):
        whole = before[s["start"]:s["end"]]
        if whole in after:
            continue
        out.append(before[at:s["start"]] + s["old"])
        at = s["end"]
    out.append(before[at:])
    md = "".join(out)
    return NOTE.sub(lambda m: m.group(0) if m.group(0) in after else "", md)


def decide_all(md: str, accept: bool) -> str:
    for s in reversed(suggestions(md)):
        keep = s["new"] if accept else s["old"]
        md = md[:s["start"]] + keep + md[s["end"]:]
    return md


def _attrs(s: dict) -> str:
    q = lambda t: t.replace('"', "'")  # noqa: E731
    a = f' data-i="{s["i"]}"'
    if s["author"]:
        a += f' author="{q(s["author"])}"'
    if s["date"]:
        a += f' date="{s["date"]}"'
    if s.get("note"):
        a += f' note="{q(" ".join(s["note"].split()))}"'
    return a


def to_spans(md: str) -> str:
    out, at = [], 0
    for s in suggestions(md):
        out.append(md[at:s["start"]])
        for text, cls in ((s["old"], "tracked-del"), (s["new"], "tracked-ins")):
            m = re.match(r"(\s*)(.*?)(\s*)$", text, re.S)       # spaces stay outside, or pandoc drops them
            if m.group(2):
                out.append(f'{m.group(1)}[{m.group(2)}]{{.{cls}{_attrs(s)}}}{m.group(3)}')
            elif text:
                out.append(text)
        at = s["end"]
    out.append(md[at:])
    return _comments("".join(out))


def _comments(md: str) -> str:
    """A comment on its own, {>>why<<}: a 💬 the page shows it under (its words in data-note)."""
    skip = _in_code(md)

    def one(m: re.Match) -> str:
        if any(a <= m.start() < b for a, b in skip):
            return m.group(0)
        t = " ".join(m.group(1).split()).replace('"', "'").replace("\\", "\\\\")
        return f'[💬]{{.critic-cmt note="{t}"}}' if t else ""
    return re.sub(r"\{>>(?!@)(.*?)<<\}", one, md, flags=re.S)


def markup(old: str, new: str, who: str = "", date: str = "") -> str:
    """One suggestion in CriticMarkup, signed when a name is given: what an edit left for later becomes in the chapter.
    Accepting it gives exactly `new`, rejecting it exactly `old` (decide()); spaces both share stay outside the marks."""
    if old == new:
        return new
    k = 0
    while k < min(len(old), len(new)) and old[k] == new[k] and old[k].isspace():
        k += 1
    j = 0
    while j < min(len(old), len(new)) - k and old[-1 - j] == new[-1 - j] and old[-1 - j].isspace():
        j += 1
    lead, o, n, trail = old[:k], old[k:len(old) - j], new[k:len(new) - j], old[len(old) - j:]
    if o and n:
        m = "{~~" + o + "~>" + n + "~~}"
    elif n:
        m = "{++" + n + "++}"
    else:
        m = "{--" + o + "--}"
    sig = ("{>>@" + who.replace("<<", "").strip() + (" " + date if date else "") + "<<}") if who.strip() else ""
    return lead + m + sig + trail


def can_markup(old: str, new: str) -> bool:
    """False when the words themselves hold CriticMarkup's own signs (the suggestion could not be read back)."""
    return not any(x in old or x in new for x in ("{++", "++}", "{--", "--}", "{~~", "~~}", "~>", "{>>", "<<}", "{==", "==}"))


_SPAN = re.compile(r"\{(\+\+|--)(?P<body>(?:(?!\{\+\+|\{--|\{~~).)*?)(?:\+\+|--)\}(?P<sig>\{>>@[^<]*<<\})?", re.S)
_PARA = re.compile(r"(\n[ \t]*\n\s*)")
_LEAD = re.compile(r"^(#{1,6}[ \t]+|[-*+][ \t]+|\d+[.)][ \t]+|>[ \t]?|\[\^[^\]\s]+\]:[ \t]*)")


_HEAD = re.compile(r"(?m)^\{~~(#{1,6}[ \t]+)([^\n]*?)~>\1([^\n]*?)~~\}")   # {~~# Old~># New~~} -> # {~~Old~>New~~}


def split_paragraphs(md: str) -> str:
    """{++A\n\nB++}{>>why<<} -> {++A++}\n\n{++B++}{>>why<<}: CriticMarkup cannot run over a paragraph break (pandoc and
    the editor both read one paragraph at a time). Each part keeps the signature; a heading's or list item's own mark
    stays outside, and a heading renamed as a whole, {~~# Old~># New~~}, becomes # {~~Old~>New~~}. The text is unchanged when nothing runs over a break."""
    md = _HEAD.sub(lambda m: m.group(1) + "{~~" + m.group(2) + "~>" + m.group(3) + "~~}", md)
    if "{++" not in md and "{--" not in md:
        return md
    skip = _in_code(md)

    def one(m: re.Match) -> str:
        body, mark, sig = m.group("body"), m.group(1), m.group("sig") or ""
        if not _PARA.search(body) or any(a <= m.start() < b for a, b in skip) or mark == "--" and not md.startswith("--}", m.end("body")):
            return m.group(0)
        if mark == "++" and not md.startswith("++}", m.end("body")):
            return m.group(0)
        out = []
        for i, piece in enumerate(_PARA.split(body)):
            if i % 2:
                out.append(piece)
                continue
            lead = _LEAD.match(piece) if i else None
            pre, core = (lead.group(0), piece[lead.end():]) if lead else ("", piece)
            out.append(pre + ("{" + mark + core + mark + "}" + sig if core.strip() else core))
        return "".join(out)
    return _SPAN.sub(one, md)
