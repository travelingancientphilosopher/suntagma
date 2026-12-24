#!/usr/bin/env python3
"""
Move pandoc-markdown footnote definitions (`[^key]: ...`) so each one sits
directly beneath the paragraph that first references it -- the layout this
volume's chapters use (and the one `extract_comments.py` / `make import`
expect), which is also the most comfortable one to edit by hand.

    python3 scripts/ingest/organize_footnotes.py chapters/02-jones-diogenes-laertius.md
        # dry run: says what would move
    python3 scripts/ingest/organize_footnotes.py chapters/02-....md --apply
        # rewrite the file in place
    python3 scripts/ingest/organize_footnotes.py chapters/02-....md --out other.md

What it does, precisely:
  * every definition (including indented continuation paragraphs) is lifted
    out of its current position and put straight after the block (paragraph,
    heading, table, ...) where its key is first referenced, in the order the
    references appear; several notes in one paragraph keep their order;
  * a note that is referenced from inside another note goes right after
    that note;
  * a definition nobody references stays where it is (listed in the report);
  * keys are never renamed, text is never touched, `<!-- ... -->` blocks
    (REVIEW comments, TODOs) stay where they are -- they just end up after
    the paragraph's notes, the layout `make import` itself writes;
  * running it twice changes nothing.
Frontmatter and everything that isn't a footnote definition is left as is.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_comments as ec  # noqa: E402  (parse_blocks understands definitions + continuations)

_REF_RE = re.compile(r"\[\^([^\]\s]+)\]")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def refs_in(text: str) -> list[str]:
    """Footnote keys referenced in text, in order, ignoring HTML comments
    and a leading `[^key]:` definition marker."""
    text = _HTML_COMMENT_RE.sub("", text)
    text = re.sub(r"^\[\^[^\]\s]+\]:", "", text.lstrip())
    return _REF_RE.findall(text)


def organize(md_text: str) -> tuple[str, dict]:
    blocks = ec.parse_blocks(md_text)
    defs = {}
    for b in blocks:
        if b.kind == "def" and b.key and b.key not in defs:
            defs[b.key] = b
    placed: set[str] = set()
    moved = 0

    def place_after(text: str, out: list) -> None:
        nonlocal moved
        for key in refs_in(text):
            if key in defs and key not in placed:
                placed.add(key)
                d = defs[key]
                out.append(ec.Block("def", d.text, "\n\n", key))
                moved += 1
                place_after(d.text, out)          # notes cited from inside this note

    out: list = []
    for b in blocks:
        if b.kind == "def":
            continue                               # re-inserted below (or kept, if unreferenced)
        out.append(b)
        if b.kind == "para":
            place_after(b.text, out)

    unreferenced = [k for k in defs if k not in placed]
    # unreferenced definitions stay roughly where they were: collect at the end
    for k in unreferenced:
        d = defs[k]
        out.append(ec.Block("def", d.text, "\n\n", k))

    # separators: one blank line between blocks, a single line break between consecutive notes; the file ends with a single newline
    for b in out:
        b.text = b.text.rstrip("\n") if b.kind != "front" else b.text
        if b.kind != "front":
            b.sep = "\n\n"          # exactly one blank line (also makes a second run a no-op)
    for cur, nxt in zip(out, out[1:]):
        if cur.kind == "def" and nxt.kind == "def":
            cur.sep = "\n"         # consecutive notes: just a line break, no blank line between them
    if out:
        out[-1].sep = "\n"
    text = ec.join_blocks(out)
    return text, {"defs": len(defs), "referenced": len(placed), "unreferenced": unreferenced}


def moved_count(old: str, new: str) -> int:
    """Number of definitions whose preceding block changed."""
    def prev_map(text):
        m, last = {}, None
        for b in ec.parse_blocks(text):
            if b.kind == "def":
                m[b.key] = last
            elif b.kind == "para":
                last = b.text
        return m
    a, b = prev_map(old), prev_map(new)
    return sum(1 for k in a if a[k] != b.get(k))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("md", type=Path)
    ap.add_argument("--apply", action="store_true", help="rewrite the file in place (default: dry run)")
    ap.add_argument("--out", type=Path, help="write the result here instead")
    args = ap.parse_args()

    old = args.md.read_text(encoding="utf-8")
    new, info = organize(old)
    n = moved_count(old, new)
    print(f"{args.md.name}: {info['defs']} footnote definition(s), {n} moved under their paragraph.")
    if info["unreferenced"]:
        print("  never referenced in the text (left at the end): " + ", ".join(f"[^{k}]" for k in info["unreferenced"]))
    missing = sorted({k for b in ec.parse_blocks(old) if b.kind == "para" for k in refs_in(b.text)} - set(
        b.key for b in ec.parse_blocks(old) if b.kind == "def"))
    if missing:
        print("  referenced but never defined: " + ", ".join(f"[^{k}]" for k in missing))
    if new == old:
        print("  already organized -- nothing to change.")
        return
    if args.out:
        args.out.write_text(new, encoding="utf-8")
        print(f"  wrote {args.out}")
    elif args.apply:
        args.md.write_text(new, encoding="utf-8")
        print(f"  rewrote {args.md}")
    else:
        print("  (dry run -- rerun with --apply to rewrite the file)")


if __name__ == "__main__":
    main()
