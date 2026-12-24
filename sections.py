"""sections.py --- a facing part's sections for the sidebar: number, heading, subheadings (sections.js draws them).

A section's heading is its bold first line or the ## / ### / #### line it opens with, the translation's before the
original's. A section without one shows its opening words. A heading row between sections (`# Book II {#b2}`) groups
those after it.

    GET /facing/sections?part=<stem>  ->  {ok, sig, langs, rows: [{id, k, t, ...}]}
      k   "p" a section, "h" a heading row (lv: its level)
      t   the words to show, s the side they come from; w: they are the opening words, not a heading
      o   the original's heading, when t is the translation's (for the search and the tooltip)
      g   not translated yet
      sub [[level, words, side], ...] the headings inside the section
"""
from __future__ import annotations

import re
from pathlib import Path

import critic
import facing as FC
import xrefs
from texchars import dashes

FM = FC.FM
HEAD = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*(?:\{[^{}\n]*\})?[ \t]*$", re.M)
OPENING = 70                                              # characters of a section's opening words
TITLE = 300


def plain(md: str) -> str:
    """Markdown as the words a reader sees; an open suggestion shows the old wording, as in a paper's outline."""
    t = re.sub(r"\{>>.*?<<\}", "", critic.decide_all(md, False), flags=re.S) if "{" in md else md
    t = re.sub(r"\\([\[\]*_`])", lambda m: chr(0xE000 + ord(m.group(1))), t)       # \[1\] is a bracket, not a link
    t = re.sub(r"\\([^\w\s])", r"\1", xrefs.plain(t))
    return dashes(re.sub("[\ue000-\ue0ff]", lambda m: chr(ord(m.group(0)) - 0xE000), t).strip())


def without_number(title: str, bid: str) -> str:
    """'80. On X' in section 80 (or '3. On X' in 1.3) -> 'On X': the number has a column of its own."""
    for n in (bid, bid.rsplit(".", 1)[-1]):
        m = re.match(r"(?:§\s*)?[\[(]?" + re.escape(n) + r"(?![\w])[\])]?[.:)]?(?:\s+|$)", title)
        if m:
            return title[m.end():]
    return title


def heads(b) -> tuple[str, list, str]:
    """A section's (heading, headings inside it, opening words) on one side."""
    if not b:
        return "", [], ""
    text = re.sub(r"<!--.*?-->", "", b.text, flags=re.S).strip("\n")
    title, body = FM.split_title(text)
    if not title:
        m = HEAD.match(body.lstrip())
        if m:
            title, body = m.group(2), body.lstrip()[m.end():]
    subs = [(len(m.group(1)), plain(m.group(2))[:TITLE]) for m in HEAD.finditer(body)]
    words = re.sub(r"(?m)^\[\^[^\]]+\]:.*$|^>[ \t]?|^:{3,}.*$", "", HEAD.sub("", body))
    words = plain(words)
    if len(words) > OPENING:
        words = words[:OPENING].rsplit(" ", 1)[0].rstrip(" ,;:.·") + "…"
    return without_number(plain(title), b.id)[:TITLE], [x for x in subs if x[1]], words


def rows(left, right) -> list[dict]:
    out = []
    for r in FM.align(left, right):
        if r.kind == "h":
            t = [(plain(b.text), s) for b, s in ((r.right, "right"), (r.left, "left")) if b and plain(b.text)]
            if t:
                out.append({"id": r.id, "k": "h", "lv": (r.right or r.left).level, "t": t[0][0][:TITLE], "s": t[0][1]})
            continue
        (rt, rs, rw), (lt, ls, lw) = heads(r.right), heads(r.left)
        t, s = (rt, "right") if rt else (lt, "left") if lt else (rw, "right") if rw else (lw, "left")
        row = {"id": r.id, "k": "p", "t": t, "s": s}
        if not (rt or lt):
            row["w"] = 1
        if rt and lt:
            row["o"] = lt
        left_as_is = (r.left and r.left.untranslated) or (r.right and r.right.untranslated)
        if not FM.filled(r.right) and not left_as_is:
            row["g"] = 1
        subs = [(n, x, "right") for n, x in rs] or [(n, x, "left") for n, x in ls]
        if subs:
            row["sub"] = subs
        out.append(row)
    return out


def part_sig(root: Path, part: str) -> str:
    """Changes when either side's file does (the sidebar asks for the sections again only then)."""
    return "/".join(FC.sig(f) for f in FM.part_files(root, part))


def route_get(v: dict, q: dict) -> dict:
    root = Path(v["path"])
    e = FC.entry_for(root, (q.get("part") or [""])[0])
    if not e:
        return {"ok": False, "error": "No such part"}
    sig = part_sig(root, e.target)                        # before reading: a save in between is asked for again
    left, right, _ = FM.pair(root, e.target)
    st = FM.settings(root)
    return {"ok": True, "sig": sig, "langs": {"left": st["left"], "right": st["right"]}, "rows": rows(left, right)}
