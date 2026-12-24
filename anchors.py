"""anchors.py --- keep review comments attached to their words.

A comment thread in a chapter file looks like
    <!-- REVIEW anchored to: "the phrase it was written on"
    - **Name** (date): text
    -->
and sits right after the paragraph that holds the phrase. When the phrase disappears from that paragraph (somebody
rewrote the sentence), the comment must not become homeless. The rule:

  * If the paragraph was changed in the app, the anchor follows the edit: it becomes the words that now stand where the
    old phrase stood (matched word by word before and after).
  * If the phrase is simply not there (and nothing says where it went), the anchor moves to the LAST WORD of the paragraph.

The same rule is used by the Read view (when it cannot find the phrase it marks the last word), by the paragraph editor,
and by the checks (a comment whose phrase is not found is listed, with a button that applies the rule).
Words are compared without punctuation, quotation-mark style, case or markup, so "Plato’s *Republic*" matches
"Plato's Republic".
"""
from __future__ import annotations

import difflib
import re

import reviewunits as RU

_Q = {"‘": "'", "’": "'", "‛": "'", "“": '"', "”": '"', "„": '"', "–": "-", "—": "-", "−": "-", " ": " "}
# `anchored to: "words"`, and ` (2)` after it when the words are found more than once in the paragraph and the comment
# is on a later one (the 2nd, 3rd ...). Counted in the paragraph's text as read, case and quotation-mark style aside.
HEAD = re.compile(r'anchored to:\s*"(?P<a>.*)"(?:\s*\((?P<n>\d+)\))?\s*$')


def norm(s: str) -> str:
    """The text as the anchors are counted in: curly quotes straight, any space a plain space, lower case."""
    return re.sub(r"\s", " ", re.sub(r"[“”„″]", '"', re.sub(r"[‘’‛′]", "'", s))).lower()


def occurrence(text: str, phrase: str, at: int) -> int:
    """Which occurrence of `phrase` in `text` starts at character `at` (1 for the first), counting as the editor does."""
    t, a = norm(text), norm(_clean_anchor(phrase))
    if not a:
        return 1
    n, i = 1, t.find(a)
    while 0 <= i < at:
        n += 1
        i = t.find(a, i + 1)
    return n


def head_suffix(n: int | None) -> str:
    return f" ({n})" if n and n > 1 else ""


def plain(md: str) -> str:
    """Markdown -> the words as a reader sees them (footnote marks, citations, comments and markup dropped)."""
    s = re.sub(r"<!--.*?-->", " ", md, flags=re.S)
    s = re.sub(r"^#{1,6}\s+", "", s)
    s = re.sub(r"\[\^[^\]\s]+\]", "", s)
    s = re.sub(r"\[@[^\]]*\]", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"\[([^\]]*)\]\{[^}]*\}", r"\1", s)
    s = s.replace("==", "")
    s = re.sub(r"\*\*|__|\*|(?<![\w])_|_(?![\w])", "", s)
    s = re.sub(r"\\(.)", r"\1", s)
    return s


def _key(tok: str) -> str:
    t = "".join(_Q.get(c, c) for c in tok).lower()
    t = re.sub(r"\W+", "", t)
    return "" if re.fullmatch(r"\d{4}[a-z]?", t) else t        # years: citations are drawn differently in the file and on the page


def words(md: str) -> tuple[str, list[tuple[int, int, str]]]:
    """(plain text, [(start, end, key)] of the real words; tokens that are only punctuation are left out)."""
    p = plain(md)
    out = []
    for m in re.finditer(r"\S+", p):
        k = _key(m.group(0))
        if k:
            out.append((m.start(), m.end(), k))
    return p, out


def _clean_anchor(a: str) -> str:
    return re.sub(r"\s*(\.\.\.|…)\s*$", "", a).strip()


def find(body: str, anchor: str, loose: bool = True, occ: int = 1) -> tuple[int, int] | None:
    """Word positions [i, j) of the anchor in the paragraph, or None. Like the Read view: the whole phrase first,
    then its first ~40 characters; with `loose`, also a long enough stretch of it. `occ`: the 2nd, 3rd ... time the
    words occur (the first when there are fewer)."""
    a = _clean_anchor(anchor)
    if not a:
        return None
    if occ > 1:
        p, wb = words(body)
        t, na = norm(p), norm(a)
        i, k = t.find(na), 1
        while i >= 0 and k < occ:
            i, k = t.find(na, i + 1), k + 1
        if i >= 0 and wb:
            s = next((x for x, (_, e, _) in enumerate(wb) if e > i), None)
            e = next((x for x, (st, _, _) in enumerate(wb) if st >= i + len(na)), len(wb))
            if s is not None and e > s:
                return s, e
    ka = [k for k in (_key(t) for t in a.split()) if k]
    if not ka:
        return None
    _, wb = words(body)
    kb = [k for _, _, k in wb]

    def search(seq: list[str]):
        n = len(seq)
        for i in range(0, len(kb) - n + 1):
            if kb[i:i + n] == seq:
                return i, i + n
        return None
    hit = search(ka)
    if hit:
        return hit
    head, used = [], 0
    for t in a.split():
        used += len(t) + 1
        k = _key(t)
        if k:
            head.append(k)
        if used >= 40:
            break
    if 0 < len(head) < len(ka):
        hit = search(head)
        if hit:
            return hit
    # loose: a long enough stretch of the phrase survives (a citation inside the phrase is drawn differently in the file)
    if not loose:
        return None
    m = difflib.SequenceMatcher(None, ka, kb, autojunk=False).find_longest_match(0, len(ka), 0, len(kb))
    if len(ka) >= 3 and m.size >= max(3, -(-len(ka) // 2)):
        return m.b, m.b + m.size
    return None


def last_word(body: str) -> str:
    p, w = words(body)
    if not w:
        return ""
    s, e, _ = w[-1]
    return re.sub(r"^[^\w]+|[^\w]+$", "", p[s:e])


def _header(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip().replace('"', "'").replace("-->", "--").rstrip(" .,;:!?")
    return t if len(t) <= 80 else t[:80].rsplit(" ", 1)[0].rstrip() + "..."


def moved_anchor(old_body: str, new_body: str, anchor: str, info: dict | None = None, occ: int = 1) -> str | None:
    """The new anchor after the paragraph was edited, or None when the anchor needs no change (it was not found in the
    old text either, or it is still found in the new one). info["occ"] gets the new anchor's occurrence number."""
    hit = find(old_body, anchor, occ=occ)
    if not hit or (occ == 1 and find(new_body, anchor, loose=False)):
        return None
    a, b = hit
    po, wo = words(old_body)
    pn, wn = words(new_body)
    if not wn:
        return None
    sm = difflib.SequenceMatcher(None, [k for _, _, k in wo], [k for _, _, k in wn], autojunk=False)
    matched, repl = [], []
    touched = False
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if i2 <= a or i1 >= b:
            if tag != "equal" and i1 == i2 and a < i1 < b:
                touched = True
            continue
        if tag != "equal":
            touched = True
        if tag == "equal":
            lo, hi = max(i1, a), min(i2, b)
            matched += [j1 + (k - i1) for k in range(lo, hi)]
        elif tag == "replace" and j2 > j1:
            repl += list(range(j1, j2))
    if not touched:                     # the words of the phrase were not edited: leave the anchor as it is
        if occ > 1 and matched:         # (but an earlier time the words occur may have come or gone: count again)
            n = occurrence(pn, anchor, wn[min(matched)][0])
            if n != occ:
                if info is not None:
                    info["occ"] = n
                return _clean_anchor(anchor)
        return None
    pick = None
    if matched and len(matched) >= 0.4 * (b - a):
        both = matched + repl
        pick = (min(both), max(both))
    elif repl:
        pick = (min(repl), max(repl))
    elif matched:
        pick = (min(matched), max(matched))
    if pick:
        s, e = wn[pick[0]][0], wn[pick[1]][1]
        h = _header(pn[s:e])
        if info is not None:
            info["occ"] = occurrence(pn, h, s)
        return h
    lw = last_word(new_body)
    if info is not None and lw:
        info["lost"] = True               # nothing says where the phrase went: the comment falls back to the last word
        info["occ"] = occurrence(pn, lw, pn.rfind(lw))
    return _header(lw) if lw else None


# ------------------------------------------------------------------------------------------------ in the file ---

def _anchor_of(block_body: str) -> str | None:
    first = block_body.split("\n", 1)[0]
    m = HEAD.search(first)
    return m.group("a") if m else None


def _occ_of(block_body: str) -> int:
    m = HEAD.search(block_body.split("\n", 1)[0])
    return int(m.group("n")) if m and m.group("n") else 1


def _set_anchor(block_body: str, new: str, occ: int = 1) -> str:
    first, _, rest = block_body.partition("\n")
    first = HEAD.sub(lambda m: f'anchored to: "{new}"{head_suffix(occ)}', first, count=1)
    return first + ("\n" + rest if rest or block_body.endswith("\n") else "")


_ENTRY1 = re.compile(r"^(?P<h>\s*-\s+\*\*.+?\*\*\s*\([^)]*\)\s*(?:\[RESOLVED\])?\s*:)[ \t]?(?P<t>.*)$", re.I)
LOST = "Comment previously anchored to line now not found: "


def note_lost(block_body: str, old_anchor: str) -> str:
    """Put "(Comment previously anchored to line now not found: <old words>)" on a line of its own at the top of the
    comment (the first message's text). Done once per comment."""
    if LOST in block_body or not old_anchor.strip():
        return block_body
    lines = block_body.split("\n")
    for i, ln in enumerate(lines[1:], 1):
        m = _ENTRY1.match(ln)
        if m:
            note = "(" + LOST + re.sub(r"\s+", " ", old_anchor).strip() + ")"
            pad = re.match(r"\s*", ln).group(0) + "  "
            lines[i] = m.group("h") + " " + note + (("\n" + pad + m.group("t")) if m.group("t").strip() else "")
            break
    return "\n".join(lines)


def follow_edit(blocks: list, i: int, old_body: str, new_body: str) -> list[tuple[str, str]]:
    """Paragraph i of `blocks` was just edited. Update the anchors of the comment threads that follow it.
    Returns [(old anchor, new anchor)]."""
    done = []
    j = i + 1
    while j < len(blocks) and RU._cls(blocks[j].body) == "comment":
        a = _anchor_of(blocks[j].body)
        if a:
            info: dict = {}
            occ = _occ_of(blocks[j].body)
            new = moved_anchor(old_body, new_body, a, info, occ)
            if new and (new != a or info.get("occ", 1) != occ):
                body = _set_anchor(blocks[j].body, new, info.get("occ", 1))
                if info.get("lost"):
                    body = note_lost(body, a)
                blocks[j] = RU.Block(body, blocks[j].tail)
                done.append((a, new))
        j += 1
    return done


def host_of(blocks: list, j: int) -> int | None:
    """Index of the paragraph a comment block belongs to (the nearest text or heading block before it)."""
    k = j - 1
    while k >= 0:
        c = RU._cls(blocks[k].body) if blocks[k].body.strip() else "blank"
        if c in ("text", "heading"):
            return k
        if c in ("comment", "flag", "blank") or re.match(r"(?:<{7}|={7}|>{7})", blocks[k].body):
            k -= 1
            continue
        return None
    return None


def check(raw: str) -> list[dict]:
    """Comments (not resolved) whose anchored phrase is not found in their paragraph:
    [{idx, anchor, host, last, sig}]. `idx` counts the REVIEW blocks of the file, like the Read view does."""
    import hashlib
    B = RU.parse_blocks(raw)
    out, n = [], -1
    for j, b in enumerate(B):
        if RU._cls(b.body) != "comment":
            continue
        n += 1
        a = _anchor_of(b.body)
        if not a or re.search(r"\[RESOLVED\]", b.body.split("\n", 2)[1] if "\n" in b.body else "", re.I):
            continue
        if re.match(r"<!--\s*REVIEW(?:-AUTHOR)?\s+on\s+\[\^", b.body):
            continue
        h = host_of(B, j)
        if h is None:
            continue
        if find(B[h].body, a, occ=_occ_of(b.body)) is None and _clean_anchor(a):
            out.append({"idx": n, "block": j, "host": h, "anchor": a, "last": last_word(B[h].body),
                        "sig": hashlib.md5(b.body.encode("utf-8")).hexdigest()})
    return out


def fix(raw: str, idx: int) -> tuple[str, str, str] | None:
    """Apply the fallback to comment number idx: -> (new text, old anchor, new anchor), or None."""
    B = RU.parse_blocks(raw)
    for item in check(raw):
        if item["idx"] == idx and item["last"]:
            j = item["block"]
            pl = plain(B[item["host"]].body)
            occ = occurrence(pl, item["last"], pl.rfind(item["last"]))
            B[j] = RU.Block(note_lost(_set_anchor(B[j].body, _header(item["last"]), occ), item["anchor"]), B[j].tail)
            return "".join(b.body + b.tail for b in B), item["anchor"], _header(item["last"])
    return None
