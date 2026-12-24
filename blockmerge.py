#!/usr/bin/env python3
"""blockmerge.py --- a three-way merge that understands a chapter as paragraphs, not as lines.

Git merges by lines; a paragraph is one long line, so two people editing different sentences of the same paragraph
conflict. This merges by block (paragraph, heading, footnote, comment thread), and inside a block that both sides
changed it merges word by word. It only reports a conflict where both changed the very same words, or one deleted
what the other edited.

  * New paragraphs added at the same place by both people are both kept (if identical, once).
  * Comment threads (<!-- REVIEW ... -->): two people replying to the same thread, or one replying while the other
    resolves it, merge without conflict (replies are kept in the order they were written).
  * Anything left over is written as a conflict, one block at a time:

        <<<<<<< yours
        ...paragraph as you have it...
        =======
        ...paragraph as the other has it...
        >>>>>>> others

    (During a sync, which Git runs as a rebase, "ours" is the other people's text and "theirs" is yours; the labels
    written here say which is which, and the Changes-to-settle page of the app reads them.)
Use as a Git merge driver (volume.py sets this up):  blockmerge.py %O %A %B %L %P   (base, ours = result file, theirs).
Exit status 0: merged cleanly. 1: written with conflict blocks.
Standard library only; reuses the block parser of reviewunits.py.
"""
from __future__ import annotations

import difflib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reviewunits as RU  # noqa: E402

Seg = tuple  # ("ok", items) | ("conflict", a_items, b_items)


def _regions(base_keys: list, x: list, x_keys: list, side: str):
    """Changed stretches of x against base: (start, end in base, replacement payload, side)."""
    return [(i1, i2, list(x[j1:j2]), side) for tag, i1, i2, j1, j2 in
            difflib.SequenceMatcher(None, base_keys, x_keys, autojunk=False).get_opcodes() if tag != "equal"]


def diff3(base: list, a: list, b: list, key=lambda x: x, resolve=None) -> list[Seg]:
    """Merge two edits of `base`. Items are compared by key(); payloads are carried through.
    resolve(base_span, a_span, b_span) may return a merged list for a span both sides changed, or None."""
    kbase, ka, kb = [key(x) for x in base], [key(x) for x in a], [key(x) for x in b]
    allr = sorted(_regions(kbase, a, ka, "a") + _regions(kbase, b, kb, "b"), key=lambda r: (r[0], r[1]))
    clusters: list[list] = []
    for r in allr:
        if clusters:
            c = clusters[-1]
            hi = max(x[1] for x in c)
            both_ins_here = r[0] == r[1] == hi and any(x[0] == x[1] == hi and x[3] != r[3] for x in c)
            if r[0] < hi or both_ins_here:
                c.append(r)
                continue
        clusters.append([r])
    out: list[Seg] = []
    pos = 0

    def ok(items):
        if items:
            if out and out[-1][0] == "ok":
                out[-1] = ("ok", out[-1][1] + list(items))
            else:
                out.append(("ok", list(items)))

    for c in clusters:
        lo, hi = min(x[0] for x in c), max(x[1] for x in c)
        ok(base[pos:lo])

        def apply(side):
            seq, p = [], lo
            for i1, i2, rep, s in c:
                if s == side:
                    seq += base[p:i1] + rep
                    p = i2
            return seq + base[p:hi]
        sides = {x[3] for x in c}
        if len(sides) == 1:
            ok(apply(next(iter(sides))))
        else:
            sa, sb = apply("a"), apply("b")
            if [key(x) for x in sa] == [key(x) for x in sb]:
                ok(sa)
            else:
                m = resolve(base[lo:hi], sa, sb) if resolve else None
                if m is not None:
                    ok(m)
                else:
                    out.append(("conflict", sa, sb))
        pos = hi
    ok(base[pos:])
    return out


# ---------------------------------------------------------------------------------------------- words, lines, blocks

def _text_resolve(ba, bb, bc):
    """Both sides changed the same paragraph: merge the words."""
    toks = lambda s: RU._tokens(s)  # noqa: E731
    segs = diff3(toks(ba), toks(bb), toks(bc))
    if any(s[0] == "conflict" for s in segs):
        return None
    return "".join("".join(s[1]) for s in segs)


def _comment_resolve(ba, bb, bc):
    """Both sides changed the same comment thread: merge the lines; replies added by both are all kept, oldest first."""
    def stamp(items):
        m = re.search(r"\((\d{4}-\d\d-\d\dT[\d:]+Z?)\)", items[0]) if items else None
        return m.group(1) if m else ""

    def both_appended(base_span, x, y):
        if not base_span and x and y:
            return sum(sorted([x, y], key=stamp), [])
        return None
    segs = diff3(ba.split("\n"), bb.split("\n"), bc.split("\n"), resolve=both_appended)
    if any(s[0] == "conflict" for s in segs):
        return None
    return "\n".join(line for s in segs for line in s[1])


def _block_resolve(base_span, a_span, b_span):
    # one block against one block, changed on both sides
    if len(base_span) == 1 and len(a_span) == 1 and len(b_span) == 1:
        bb, ba, bc = base_span[0], a_span[0], b_span[0]
        cls = RU._cls(bb.body)
        if cls == "comment":
            m = _comment_resolve(bb.body, ba.body, bc.body)
        elif cls in ("text", "footnote", "heading"):
            m = _text_resolve(bb.body, ba.body, bc.body)
        else:
            m = None
        if m is not None:
            return [RU.Block(m, ba.tail)]
        return None
    # both inserted (a run of) new blocks at the same spot and nothing else: keep both, ours first
    if not base_span:
        ka, kb = [x.body for x in a_span], [x.body for x in b_span]
        if ka == kb:
            return list(a_span)
        return list(a_span) + [x for x in b_span if x.body not in ka]
    return None


def merge3(base: str, ours: str, theirs: str, labels: tuple[str, str] = ("yours", "others")) -> tuple[str, int]:
    """-> (merged text, number of conflicts). `labels` name the two sides in the conflict marks."""
    B, A, T = RU.parse_blocks(base), RU.parse_blocks(ours), RU.parse_blocks(theirs)
    segs = diff3(B, A, T, key=lambda x: x.body, resolve=_block_resolve)
    out: list[str] = []
    n = 0

    def emit(blocks):
        for blk in blocks:
            out.append(blk.body + blk.tail)

    def ensure_gap():
        if out and not out[-1].endswith("\n\n"):
            out[-1] = out[-1].rstrip("\n") + "\n\n"
    for s in segs:
        if s[0] == "ok":
            emit(s[1])
        else:
            n += 1
            ensure_gap()
            out.append(f"<<<<<<< {labels[0]}\n\n")
            emit(s[1]); ensure_gap()
            out.append("=======\n\n")
            emit(s[2]); ensure_gap()
            out.append(f">>>>>>> {labels[1]}\n\n")
    text = "".join(out)
    if ours.endswith("\n") and not text.endswith("\n"):
        text += "\n"
    return text, n


def _rebasing() -> bool:
    """Is Git in the middle of a rebase (a sync)? Then its "ours" is what the others wrote and "theirs" is yours."""
    try:
        import subprocess
        for d in ("rebase-merge", "rebase-apply"):
            r = subprocess.run(["git", "rev-parse", "--git-path", d], capture_output=True, text=True, timeout=10)
            if r.returncode == 0 and Path(r.stdout.strip()).exists():
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print(__doc__)
        return 2
    base, ours, theirs = (Path(p) for p in argv[1:4])
    rd = lambda p: p.read_bytes().decode("utf-8")  # noqa: E731
    labels = ("others", "yours") if _rebasing() else ("yours", "others")
    text, n = merge3(rd(base), rd(ours), rd(theirs), labels)
    ours.write_bytes(text.encode("utf-8"))
    return 1 if n else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
