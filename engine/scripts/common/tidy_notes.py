#!/usr/bin/env python3
"""tidy_notes.py --- put a Markdown file's footnote texts ([^key]: ...) in one place.

  where = "para": each note's text right under the paragraph (or list, quotation, table) that first marks it,
                  after any comment block that follows that paragraph;
  where = "end":  all of them at the end of the file, in the order of their marks.

Note texts sit one per line, with no blank line between them (a note of several paragraphs keeps its own indented
lines). Notes whose mark is inside another note follow that note. Note texts with no mark left go last, unchanged.
Nothing else in the file changes: the front matter, code blocks and comments are skipped when looking for notes.

  python3 tidy_notes.py FILE.md [--where para|end] [--check]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DEF = re.compile(r"^\[\^([^\]\s]+)\]:")
MARK = re.compile(r"\[\^([^\]\s]+)\](?!:)")
FENCE = re.compile(r"^(```|~~~)")


def _split(text: str):
    """-> (front, blocks, defs): blocks are lists of lines (blank lines are blocks of their own: ['']),
    defs maps key -> the definition's lines (first line + continuation, trailing blanks dropped)."""
    lines = text.split("\n")
    i, front = 0, []
    if lines and lines[0] == "---":                                   # YAML front matter stays as it is
        j = 1
        while j < len(lines) and lines[j] not in ("---", "..."):
            j += 1
        front, i = lines[: j + 1], j + 1
    blocks, defs, order = [], {}, []
    cur: list[str] = []
    fence = None
    in_cm = False

    def flush():
        nonlocal cur
        if cur:
            blocks.append(cur)
            cur = []

    while i < len(lines):
        ln = lines[i]
        if fence:
            cur.append(ln)
            if ln.startswith(fence):
                fence = None
            i += 1
            continue
        if in_cm:
            cur.append(ln)
            if "-->" in ln:
                in_cm = False
            i += 1
            continue
        m = FENCE.match(ln)
        if m:
            fence = m.group(1)
            cur.append(ln)
            i += 1
            continue
        if ln.lstrip().startswith("<!--") and "-->" not in ln:
            in_cm = True
            cur.append(ln)
            i += 1
            continue
        d = DEF.match(ln)
        if d:
            flush()
            body = [ln]
            j = i + 1
            while j < len(lines):
                nx = lines[j]
                if nx.strip() == "":
                    k = j
                    while k < len(lines) and lines[k].strip() == "":
                        k += 1
                    if k < len(lines) and re.match(r"^( {2,}|\t)\S", lines[k]):
                        body.extend(lines[j:k])
                        j = k
                        continue
                    break
                if re.match(r"^( {2,}|\t)", nx):
                    body.append(nx)
                    j += 1
                    continue
                if DEF.match(nx) or nx.strip() == "":
                    break
                body.append(nx)                                       # a lazy continuation line
                j += 1
            key = d.group(1)
            if key not in defs:
                defs[key] = body
                order.append(key)
            else:                                                     # a second text for the same key: kept as is
                blocks.append(body)
            i = j
            continue
        if ln.strip() == "":
            flush()
            blocks.append([""])
        else:
            cur.append(ln)
        i += 1
    flush()
    return front, blocks, defs, order


def _is_comment(b: list[str]) -> bool:
    return bool(b) and b[0].lstrip().startswith("<!--")


def _marks(lines: list[str], defs: dict) -> list[str]:
    out = []
    for ln in lines:
        if DEF.match(ln):
            ln = ln[DEF.match(ln).end():]
        for m in MARK.finditer(ln):
            if m.group(1) in defs and m.group(1) not in out:
                out.append(m.group(1))
    return out


def tidy(text: str, where: str = "para") -> str:
    if where not in ("para", "end"):
        raise ValueError("where is para or end")
    trail = text.endswith("\n")
    front, blocks, defs, order = _split(text.rstrip("\n") if trail else text)
    if not defs:
        return text
    placed: set[str] = set()

    def chain(keys):                                                  # a note, then the notes marked inside it
        out = []
        for k in keys:
            if k in placed:
                continue
            placed.add(k)
            out.append(k)
            out.extend(chain(_marks(defs[k], defs)))
        return out

    # the text without blank-line runs: merge into units (a list and its items, a paragraph and its comments)
    units: list[list[str]] = []
    for b in blocks:
        if b == [""]:
            continue
        if units and (_is_comment(b) or re.match(r"^( {2,}|\t)\S", b[0]) or
                      (re.match(r"^\s*([-*+]|\d+[.)])\s", b[0]) and re.match(r"^\s*([-*+]|\d+[.)])\s", units[-1][0]))):
            units[-1] = units[-1] + [""] + b
        else:
            units.append(list(b))
    body: list[str] = []
    tail: list[str] = []
    for u in units:
        keys = chain(_marks(u, defs))
        body.append("\n".join(u))
        if keys:
            notes = "\n".join("\n".join(defs[k]) for k in keys)
            (body if where == "para" else tail).append(notes)
    rest = [k for k in order if k not in placed]
    if tail:
        body.append("\n".join(tail))
    if rest:
        body.append("\n".join("\n".join(defs[k]) for k in rest))
    out = "\n\n".join(body)
    if front:
        out = "\n".join(front) + "\n\n" + out
    return out + ("\n" if trail else "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Put footnote texts under their paragraphs, or all at the end.")
    ap.add_argument("file", type=Path)
    ap.add_argument("--where", choices=("para", "end"), default="para")
    ap.add_argument("--check", action="store_true", help="only say whether the file would change")
    a = ap.parse_args(argv)
    t = a.file.read_text(encoding="utf-8")
    new = tidy(t, a.where)
    if new == t:
        print(f"{a.file}: the notes are already in place")
        return 0
    if a.check:
        print(f"{a.file}: the notes would move")
        return 1
    a.file.write_text(new, encoding="utf-8")
    print(f"{a.file}: notes moved ({'under their paragraphs' if a.where == 'para' else 'to the end'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
