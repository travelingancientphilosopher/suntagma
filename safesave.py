"""safesave.py --- saving a text that something else may have changed in the meantime.

A page saves against the text it last saw (its signature). When the file differs from that text (another window, Sync,
the stage or the details changed), the two sets of changes are put together paragraph by paragraph, and word by word
inside a paragraph (blockmerge.merge3). Only the same words changed on both sides stop a save; the page then asks
whose words to keep, and nothing is dropped in the meantime.

The texts pages have seen are remembered here (in memory; the app is one process), by path and signature.
After a merged save the page goes on from its own text: its signature is that of what it sent, not of the file.
"""
from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from pathlib import Path

LOCK = threading.RLock()                    # one save at a time: the check of the file and the writing belong together
_SEEN: "OrderedDict[tuple[str, str], str]" = OrderedDict()
KEEP = 80
CLASH = re.compile(r"<<<<<<< yours\n\n(.*?)=======\n\n.*?>>>>>>> others\n\n", re.S)


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def seen(path: Path | str, text: str, sig: str = "") -> str:
    """Remember what a page was shown (or has saved); returns its signature (md5, or the one given)."""
    s = sig or md5(text)
    with LOCK:
        k = (str(path), s)
        _SEEN[k] = text
        _SEEN.move_to_end(k)
        while len(_SEEN) > KEEP:
            _SEEN.popitem(last=False)
    return s


def base(path: Path | str, sig: str) -> str | None:
    with LOCK:
        return _SEEN.get((str(path), sig))


def merge(old: str, mine: str, now: str, keep_mine: bool = False) -> tuple[str | None, bool]:
    """-> (the text to write, whether others' changes are in it); None when the same words were changed on both sides."""
    if now == old:
        return mine, False
    if mine == old or mine == now:
        return now, now != mine
    import blockmerge as BM
    if "<<<<<<<" in old + mine + now:       # a chapter with Git conflicts to settle: not something to merge again
        return (mine, False) if keep_mine else (None, False)
    out, n = BM.merge3(old, mine, now)
    if n:
        if not keep_mine:
            return None, False
        out = CLASH.sub(lambda m: m.group(1), out)
    return out, True
