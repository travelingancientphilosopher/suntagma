#!/usr/bin/env python3
"""
List of "asks" for one chapter's author(s): every unresolved comment thread in the chapter, as plain text you can
paste into an email (or Markdown with --format markdown).

Each ask gives the section it is in, the passage it refers to (quoted), and the whole thread, oldest message first.
A thread whose last message is by one of the chapter's own authors is left out by default, because the ball is
with the editors then (--all keeps it). Resolved threads are always left out.

Usage:
    python3 scripts/checks/author_asks.py 06-ellison-platonists
    python3 scripts/checks/author_asks.py 06-ellison-platonists --format markdown --no-greeting
    python3 scripts/checks/author_asks.py 06-ellison-platonists --only 0,3      # chosen threads by number
    python3 scripts/checks/author_asks.py 06-ellison-platonists --json          # the list, for the app
    make author-asks CHAPTER=<id> [ALL=1] [FORMAT=markdown]                               # writes build/asks-<id>.txt

Only the author-facing comments (`<!-- REVIEW-AUTHOR`) with --author-facing.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import json
import re
import sys
from datetime import datetime

from project import CHAPTERS

REVIEW_RE = re.compile(r"<!--\s*REVIEW(?P<af>-AUTHOR)?\b(?P<head>[^\n]*)\n(?P<body>.*?)-->", re.S)
ENTRY_RE = re.compile(r"^(?P<ind>\s*)-\s+\*\*(?P<who>.+?)\*\*\s*\((?P<when>[^)]*)\)\s*(?P<res>\[RESOLVED\])?\s*:\s?(?P<text>.*)$", re.I)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*(?:\{[^}]*\})?\s*$", re.M)
FM_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)


def _authors(text: str) -> list[str]:
    m = FM_RE.match(text)
    if not m:
        return []
    return [a.strip().strip("'\"") for a in re.findall(r"^\s+-\s+name:\s*(.+?)\s*$", m.group(1), re.M)]


def _title(text: str) -> str:
    m = FM_RE.match(text)
    t = re.search(r"^title:\s*(.+?)\s*$", m.group(1), re.M) if m else None
    return re.sub(r"\s*//\s*", " ", t.group(1).strip("'\"")) if t else ""


def _date(s: str) -> str:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).strftime("%-d %b %Y")
    except ValueError:
        return s[:10]


def _same(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


def threads(text: str) -> list[dict]:
    """Every REVIEW block as {idx, anchor, section, resolved, author_facing, entries[{who, when, reply, lines}]}."""
    heads = [(m.start(), m.group(2)) for m in HEADING_RE.finditer(text)]
    out = []
    for n, m in enumerate(REVIEW_RE.finditer(text)):
        ents: list[dict] = []
        for ln in m["body"].splitlines():
            e = ENTRY_RE.match(ln)
            if e:
                ents.append({"who": e["who"], "when": e["when"], "reply": bool(e["ind"]), "resolved": bool(e["res"]), "lines": [e["text"]]})
            elif ents:
                ents[-1]["lines"].append(re.sub(r"^ {1,6}", "", ln))
        if not ents:
            continue
        a = re.search(r'anchored to:\s*"(.*)"(?:\s*\(\d+\))?\s*$', m["head"].strip())
        note = re.match(r"\s*on\s+\[\^([^\]\s]+)\]", m["head"])
        sec = ""
        for pos, h in heads:
            if pos < m.start():
                sec = h
        for e in ents:
            e["text"] = "\n".join(e.pop("lines")).strip("\n")
        out.append({"idx": n, "anchor": a.group(1) if a else "", "note": note.group(1) if note else "", "section": sec,
                    "resolved": ents[0]["resolved"], "author_facing": bool(m.group("af")), "entries": ents})
    return out


def pick(text: str, include_answered: bool = False, only: list[int] | None = None, author_facing: bool = False) -> tuple[list[dict], int]:
    """(the asks, how many open threads were left out because an author spoke last)."""
    authors = _authors(text)
    asks, skipped = [], 0
    for t in threads(text):
        first_who = t["entries"][0]["who"]
        if t["resolved"] or (author_facing and not t["author_facing"]):
            continue
        if re.fullmatch(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+", first_who):      # a tool's own note (e.g. link-citations), not a person
            continue
        t["awaiting_editors"] = any(_same(t["entries"][-1]["who"], a) for a in authors)
        if only is not None and t["idx"] not in only:
            continue
        if only is None and t["awaiting_editors"] and not include_answered:
            skipped += 1
            continue
        asks.append(t)
    return asks, skipped


def _indent(s: str, pad: str) -> str:
    return "\n".join((pad + ln) if ln.strip() else "" for ln in s.split("\n"))


def render(text: str, asks: list[dict], fmt: str = "text", greeting: bool = True, cid: str = "") -> str:
    md = fmt == "markdown"
    authors = _authors(text)
    first = [a.split()[0] for a in authors if a.split()]
    title = _title(text)
    lines: list[str] = []
    if greeting:
        who = " and ".join([", ".join(first[:-1]), first[-1]] if len(first) > 1 else first) if first else "all"
        lines += [f"Dear {who},", ""]
        lines += [f"Here are the open points on your chapter{f' “{title}”' if title else ''}. Where a point refers to a passage, it is quoted first; "
                  "the earlier messages in the thread follow, oldest first.", ""]
    if not asks:
        lines.append("There are no open points." if greeting else "(no open points)")
    for k, t in enumerate(asks, 1):
        where = f"in “{t['section']}”" if t["section"] else "general"
        head = f"{k}. " + ("General point" if not t["anchor"] and not t["note"] else (f"On footnote {t['note']}" if t["note"] else "On the passage")) + (f" ({where})" if t["section"] else "")
        lines.append(f"**{head}**" if md else head)
        if t["anchor"]:
            lines.append((f"> “{t['anchor']}”" if md else f"   “{t['anchor']}”"))
        for e in t["entries"]:
            label = f"{e['who']} ({_date(e['when'])})"
            pad = "   " + ("   " if e["reply"] else "")
            body = e["text"]
            if not md:
                body = re.sub(r"\*\*(.+?)\*\*|\*(.+?)\*", lambda m: m.group(1) or m.group(2), body)
                body = re.sub(r"\bTODO:\s*", "", body)
            lines.append(_indent(f"{label}: {body}", pad) if not md else _indent(("- " if not e["reply"] else "  - ") + f"*{label}:* {body}", ""))
        lines.append("")
    if greeting and asks:
        lines += ["Thank you very much!", ""]
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("chapter")
    ap.add_argument("--format", choices=["text", "markdown"], default="text")
    ap.add_argument("--all", action="store_true", help="also threads whose last message is by one of the chapter's authors")
    ap.add_argument("--only", help="comma-separated thread numbers (the idx of --json)")
    ap.add_argument("--author-facing", action="store_true", help="only <!-- REVIEW-AUTHOR comments")
    ap.add_argument("--no-greeting", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("-o", "--out", help="write to this file as well as printing")
    a = ap.parse_args()
    p = CHAPTERS / f"{a.chapter}.md"
    if not p.exists():
        sys.exit(f"no chapter '{a.chapter}' in {CHAPTERS}")
    text = p.read_text(encoding="utf-8")
    only = [int(x) for x in a.only.split(",") if x.strip().isdigit()] if a.only is not None else None
    asks, skipped = pick(text, a.all, only, a.author_facing)
    if a.json:
        everything, _ = pick(text, True, None, a.author_facing)
        for t in everything:
            t["text"] = render(text, [t], "text", False)
        print(json.dumps({"ok": True, "authors": _authors(text), "title": _title(text), "threads": everything,
                          "default": [t["idx"] for t in asks], "skipped": skipped}, ensure_ascii=False))
        return
    out = render(text, asks, a.format, not a.no_greeting, a.chapter)
    if a.out:
        Path_ = __import__("pathlib").Path
        Path_(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path_(a.out).write_text(out, encoding="utf-8")
    sys.stdout.write(out)
    if skipped:
        print(f"({skipped} open thread{'s' if skipped != 1 else ''} left out because an author wrote last; use --all to include)", file=sys.stderr)


if __name__ == "__main__":
    main()
