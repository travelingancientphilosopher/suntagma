"""reviewunits.py --- split an import (the chapter as it is now -> the merged reviewed.md) into single changes that can be
accepted or rejected one by one, and put the accepted ones together again.

Units, in document order:
  edit     a changed stretch of words inside a paragraph (tracked change, untracked edit, ...), with a little context
  insert   a block that is new (a new paragraph, a comment thread, a note left for hand work)
  delete   a block that is gone
The text is cut into blocks at blank lines (an <!-- ... --> comment counts as one block, blank lines inside it included).
compose() takes the same two texts and a decision per unit and returns the text: accept everything and you get the merged
file exactly; reject everything and you get the current chapter back.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

# citations / footnote references / links / emphasis are single tokens, so a change never cuts one in two; so are a
# backslash escape (\" cut in two printed a line break) and a dash written as -- or ---
TOKEN = re.compile(r"\\[^\w\s]|-{2,3}|\[[^\[\]\n]*\]\([^)\n]*\)|\[[^\[\]\n]*\]|\*\*[^*\n]+\*\*|\*[^*\n]+\*|\w+|\s+|[^\w\s]")


@dataclass
class Block:
    body: str          # the lines of the block, without the final line break
    tail: str          # the final line break and the blank lines after the block


@dataclass
class Unit:
    id: str
    kind: str                    # edit | insert | delete
    cls: str                     # text | footnote | heading | comment | flag | para
    where: str                   # "Paragraph 12: Wherever the history..." / "Footnote 3" ...
    old: str = ""
    new: str = ""
    ctx_l: str = ""
    ctx_r: str = ""
    block: int = 0               # index of the block (for grouping edits of one paragraph)
    prov: str = ""               # "tracked" | "untracked" | "" (unknown)
    drop: bool = False           # a note that only duplicates another card: never written
    sub: str = ""                # flags: "join" | "nomatch" | "newpara_note"
    note: str = ""               # a line of explanation shown on the card
    text: str = ""               # proposed text for a note left for hand work
    misplaced: bool = False      # a new paragraph the importer could not place (it sits after "Unplaced review comments")


@dataclass
class Plan:
    items: list = field(default_factory=list)   # ("eq", Block) | ("unit", Unit, payload)
    units: list[Unit] = field(default_factory=list)
    pn: list = field(default_factory=list)       # paragraph number reached after each item (parallel to items)
    paras: list = field(default_factory=list)    # (number, first words) of the paragraphs, for "place after paragraph N"


def parse_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    cur: list[str] = []
    gap: list[str] = []
    in_c = only_c = ended = False                # in a comment; the block is only comments so far; its last line ends one
    lead: list[str] = []

    def flush():
        nonlocal cur, gap
        if not cur:
            return
        raw = "".join(cur)
        body = raw.rstrip("\r\n")
        blocks.append(Block(body, raw[len(body):] + "".join(gap)))
        cur, gap = [], []

    for ln in text.splitlines(keepends=True):
        if in_c:
            cur.append(ln)
            if "-->" in ln:
                in_c = False
                ended = only_c and bool(re.search(r"-->\s*$", ln))
            continue
        if not ln.strip():
            (gap if cur else lead).append(ln)
            continue
        s = ln.lstrip()
        # text on the line right under a comment is a block of its own (a comment under a comment stays with it)
        if gap or (ended and not s.startswith("<!--")):
            flush()
        only_c = s.startswith("<!--") and (not cur or only_c)
        cur.append(ln)
        ended = only_c and bool(re.search(r"-->\s*$", ln))
        if s.startswith("<!--") and "-->" not in s[4:]:
            in_c = True
    flush()
    if lead:
        blocks.insert(0, Block("", "".join(lead)))
    return blocks


def _cls(body: str, in_flags: bool = False) -> str:
    s = body.lstrip()
    if s.startswith("<!--"):
        return "comment" if re.match(r"<!--\s*REVIEW\b", s) else "flag"
    if re.match(r"#{1,6}\s+Unplaced review comments", s):
        return "flag"
    if re.match(r"---\s*\n", s):
        return "heading"                                 # the front matter is not a paragraph
    if re.match(r"\[\^[^\]]+\]:", s):
        return "footnote"
    if re.match(r"#{1,6}\s", s):
        return "heading"
    return "text"


def _words(s: str, n: int = 7) -> str:
    w = re.sub(r"<!--.*?-->", " ", s, flags=re.S).split()
    return " ".join(w[:n]) + (" …" if len(w) > n else "")


def _tokens(s: str) -> list[str]:
    return TOKEN.findall(s)


def _ratio(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()


def _word_units(old: str, new: str, mk_id, where: str, cls: str, bi: int) -> list:
    """Segments of one paragraph: ("eq", text) or ("unit", Unit)."""
    tb, ta = _tokens(old), _tokens(new)
    ops = difflib.SequenceMatcher(None, tb, ta, autojunk=False).get_opcodes()
    groups: list = []                          # ("eq", [tokens]) | ("chg", old tokens, new tokens)
    for k, (tag, i1, i2, j1, j2) in enumerate(ops):
        if tag == "equal":
            toks = ta[j1:j2]
            nxt_chg = k + 1 < len(ops)
            if groups and groups[-1][0] == "chg" and nxt_chg and (i2 - i1) <= 3:
                groups[-1][1].extend(tb[i1:i2]); groups[-1][2].extend(ta[j1:j2])   # a short stretch between two changes
                continue
            groups.append(("eq", toks))
        else:
            if groups and groups[-1][0] == "chg":
                groups[-1][1].extend(tb[i1:i2]); groups[-1][2].extend(ta[j1:j2])
            else:
                groups.append(("chg", list(tb[i1:i2]), list(ta[j1:j2])))
    segs: list = []
    for g in groups:
        if g[0] == "eq":
            segs.append(("eq", "".join(g[1])))
            continue
        o, n = "".join(g[1]), "".join(g[2])
        if o.split() == n.split():                       # spacing only: just take the new text
            segs.append(("eq", n))
            continue
        segs.append(["chg", o, n])
    out = []
    for k, s in enumerate(segs):
        if isinstance(s, tuple):
            out.append(s)
            continue
        left = "".join(x[1] if isinstance(x, tuple) else x[2] for x in segs[:k])
        right = "".join(x[1] if isinstance(x, tuple) else x[2] for x in segs[k + 1:])
        cl = " ".join(left.split()[-9:])
        cr = " ".join(right.split()[:9])
        u = Unit(mk_id(), "edit", cls, where, s[1], s[2], ("… " if len(left.split()) > 9 else "") + cl, cr + (" …" if len(right.split()) > 9 else ""), bi)
        out.append(("unit", u))
    return out


def plan(before: str, after: str) -> Plan:
    B, A = parse_blocks(before), parse_blocks(after)
    kb, ka = [b.body for b in B], [a.body for a in A]
    P = Plan()
    counter = [0]

    def mk_id() -> str:
        counter[0] += 1
        return f"u{counter[0]}"

    def push(it) -> None:
        P.items.append(it)
        P.pn.append(para_no[0])

    para_no = [0]
    flags_from = [False]
    fn_re = re.compile(r"\[\^([^\]]+)\]:")

    def where_of(body: str) -> str:
        c = _cls(body)
        if c == "footnote":
            return "Footnote " + fn_re.match(body.lstrip()).group(1)
        if c == "heading":
            return "Heading: " + _words(body.lstrip("# "), 6)
        if c in ("comment", "flag"):
            return ""
        return f"Paragraph {para_no[0]}: " + _words(body)

    def note_para(body: str, gone: bool = False) -> None:
        if _cls(body) == "text":
            para_no[0] += 1
            P.paras.append((para_no[0], ("(removed) " if gone else "") + _words(body, 9)))

    def add_insert(a: Block) -> None:
        if re.match(r"#{1,6}\s+Unplaced review comments", a.body.lstrip()):
            flags_from[0] = True
        c = _cls(a.body, flags_from[0])
        if c == "text":
            para_no[0] += 1
            P.paras.append((para_no[0], _words(a.body, 9)))
        u = Unit(mk_id(), "insert", c if c != "text" else "para", where_of(a.body), "", a.body)
        P.units.append(u); push(("unit", u, a))

    def add_delete(b: Block) -> None:
        note_para(b.body, True)
        u = Unit(mk_id(), "delete", _cls(b.body) if _cls(b.body) != "text" else "para", where_of(b.body), b.body, "")
        P.units.append(u); push(("unit", u, b))

    def add_pair(b: Block, a: Block, idx: int) -> None:
        note_para(a.body)
        c = _cls(a.body)
        segs = _word_units(b.body, a.body, mk_id, where_of(a.body), c, idx)
        us = [s[1] for s in segs if s[0] == "unit"]
        if not us:                                       # only spacing differed
            push(("eq", a))
            return
        P.units.extend(us)
        push(("edit", segs, b, a))

    sm = difflib.SequenceMatcher(None, kb, ka, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(j1, j2):
                note_para(A[k].body)
                push(("eq", A[k]))
        elif tag == "insert":
            for k in range(j1, j2):
                add_insert(A[k])
        elif tag == "delete":
            for k in range(i1, i2):
                add_delete(B[k])
        else:
            i, j = i1, j1
            while i < i2 and j < j2:
                if _ratio(B[i].body, A[j].body) >= 0.5:
                    add_pair(B[i], A[j], j); i += 1; j += 1; continue
                hit = next((k for k in range(j + 1, min(j + 4, j2)) if _ratio(B[i].body, A[k].body) >= 0.5), None)
                if hit is not None:
                    while j < hit:
                        add_insert(A[j]); j += 1
                    continue
                hit = next((k for k in range(i + 1, min(i + 4, i2)) if _ratio(B[k].body, A[j].body) >= 0.5), None)
                if hit is not None:
                    while i < hit:
                        add_delete(B[i]); i += 1
                    continue
                add_delete(B[i]); i += 1                 # a rewritten paragraph: the old one goes, the new one comes
                add_insert(A[j]); j += 1
            while i < i2:
                add_delete(B[i]); i += 1
            while j < j2:
                add_insert(A[j]); j += 1
    return P


def flag_kind(body: str) -> str:
    b = body.lstrip()
    if re.match(r"<!--\s*CHANGE untracked: new paragraph found", b):
        return "newpara_note"
    if re.match(r"<!--\s*CHANGE not applied \(no matching paragraph\)", b):
        return "nomatch"
    if re.match(r"<!--\s*CHANGE not applied \(the paragraph it joins", b):
        return "join"
    return ""


def _plain(s: str) -> list[str]:
    return re.sub(r"\[\^[^\]]*\]|\[@[^\]]*\]|[*_\\]", "", s).replace("’", "'").split()


def annotate(P: Plan, T: Plan | None = None) -> Plan:
    """Tag every unit with where it came from and fold away notes that only repeat another card.

    T is the plan of the same chapter against the importer's tracked-changes-only result: a unit that is also in T was
    a tracked change in Word; one that is not was made without Track Changes."""
    seen_unplaced = False
    for u in P.units:
        if u.kind == "insert" and u.cls == "flag" and u.new.lstrip().startswith("#"):
            seen_unplaced = True
        elif seen_unplaced and u.kind == "insert" and u.cls == "para":
            u.misplaced = True
    tk = set()
    if T is not None:
        for u in T.units:
            tk.add((u.kind, u.cls, u.old, u.new))
    for u in P.units:
        if u.kind == "insert" and u.cls == "flag" and not u.new.lstrip().startswith(("<!--", "#")):
            u.cls = "para"                                   # a paragraph the importer put below the notes
        if T is not None and u.cls in ("text", "footnote", "heading", "para"):
            u.prov = "tracked" if (u.kind, u.cls, u.old, u.new) in tk else "untracked"
        if u.cls == "flag" and u.kind == "insert":
            u.sub = flag_kind(u.new)
            if u.sub == "newpara_note":
                u.drop = True
                u.note = ""
    for u in P.units:
        if u.kind == "insert" and u.cls == "flag" and re.match(r"#{1,6}\s+Unplaced review comments", u.new.lstrip()):
            u.sub, u.drop = "unplaced_head", True       # follows the cards below it
    paras = [u for u in P.units if u.kind == "insert" and u.cls == "para"]
    for u in P.units:
        if u.sub != "nomatch":
            continue
        m = re.match(r'\s*<!--\s*CHANGE not applied \(no matching paragraph\)\s*--\s*(.*?)\s+(\d{4}-\d\d-\d\d)T([\d:]+)Z?:\s*delete "(.*?)" insert "(.*)"\s*-->\s*$', u.new, re.S)
        if not m:
            continue
        who, day, hm, _old, txt = m.groups()
        u.text = txt
        a = _plain(txt)[:40]
        for p in paras:
            b = _plain(p.new)[:40]
            if a and b and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.8:
                u.drop = True
                p.prov = "tracked"
                p.note = f"Also recorded as a tracked insertion by {who}, {day} {hm[:5]}"
                break
        else:
            full = " ".join(_plain(txt))
            for e in P.units:
                if e.kind == "edit" and e.cls in ("text", "para") and len(_plain(e.new)) >= 8 and " ".join(_plain(e.new)).strip() in full:
                    u.drop = True
                    e.prov = "tracked"
                    e.note = f"Also recorded as a tracked insertion by {who}, {day} {hm[:5]}"
                    break
    return P


def compose(P: Plan, accept: dict[str, bool], override: dict[str, str] | None = None, at: dict[str, int] | None = None) -> str:
    """override: id -> replacement text (for an edit its new words, for a paragraph its text, for a note the paragraph
    that replaces it). at: id -> paragraph number the new text goes after (0 = before the first paragraph)."""
    override = override or {}
    at = at or {}

    def acc(u: Unit) -> bool:
        if u.sub == "unplaced_head":                 # the heading stays while something below it does
            k = P.units.index(u)
            return any(x.kind == "insert" and not x.drop and accept.get(x.id, True) for x in P.units[k + 1:])
        return False if u.drop else accept.get(u.id, True)

    def new_of(u: Unit) -> str:
        return override.get(u.id, u.new) if override.get(u.id, "").strip() or u.id not in override else u.new

    parts: list[tuple[int, str]] = []                # (index of the item, text)
    moved: list[tuple[int, str]] = []                # (paragraph number to follow, text)
    for k, it in enumerate(P.items):
        kind = it[0]
        if kind == "eq":
            parts.append((k, it[1].body + it[1].tail))
        elif kind == "unit":
            u, blk = it[1], it[2]
            if u.kind == "insert" and acc(u):
                txt = new_of(u)
                tail = blk.tail
                if u.id in override and u.cls == "flag":
                    tail = "\n\n"                       # a note replaced by the paragraph that was typed in
                txt = txt.rstrip("\n")
                if u.id in at:
                    moved.append((at[u.id], txt + "\n\n"))
                else:
                    parts.append((k, txt + tail))
            elif u.kind == "delete" and not acc(u):
                parts.append((k, blk.body + blk.tail))
        else:
            _, segs, b, a = it
            body, anyacc = [], False
            for sg in segs:
                if sg[0] == "eq":
                    body.append(sg[1])
                else:
                    u = sg[1]
                    if acc(u):
                        body.append(new_of(u)); anyacc = True
                    else:
                        body.append(u.old)
            parts.append((k, "".join(body) + (a.tail if anyacc else b.tail)))
    pn = P.pn
    out = ""

    def emit(p: str) -> None:
        nonlocal out
        if out and not out.endswith("\n") and p:
            out += "\n\n"
        out += p

    placed0 = False
    for k, p in parts:
        if not placed0 and pn[k] >= 1:
            for n, t in moved:
                if n == 0:
                    emit(t)
            placed0 = True
        emit(p)
        if k + 1 >= len(pn) or pn[k + 1] != pn[k]:
            for n, t in moved:
                if n == pn[k] and n > 0:
                    emit(t)
    if not placed0:
        for n, t in moved:
            if n == 0:
                emit(t)
    return out


def join_ctx(note: str) -> str:
    """The words before a deleted paragraph break, out of a "paragraph break deleted after ...[...]..." note."""
    m = re.search(r"paragraph break deleted after\s*(.*?)\s*-->\s*$", note, re.S)
    if not m:
        return ""
    t = m.group(1).replace("[", "").replace("]", "")
    return t.strip(". \n")


def _norm(s: str) -> str:
    s = re.sub(r"\[\^[^\]]*\]", "", s)
    s = re.sub(r"[*_\\]", "", s).replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(s.split())


def find_join(text: str, ctx: str) -> int | None:
    """Index of the block that ends where the paragraph break was deleted, if the paragraph after it is plain text."""
    c = _norm(ctx)[-30:]
    if len(c) < 8:
        return None
    B = parse_blocks(text)
    hits = [i for i, b in enumerate(B) if _cls(b.body) == "text" and _norm(b.body).rstrip(".,;:!? ").endswith(c.rstrip(".,;:!? "))]
    if len(hits) != 1:
        return None
    i = hits[0]
    j = i + 1
    while j < len(B) and _cls(B[j].body) in ("comment", "flag") and B[j].body.strip():
        j += 1
    if j < len(B) and _cls(B[j].body) == "text" and B[j].body.strip():
        return i
    return None


def join_after(text: str, ctx: str) -> tuple[str, bool]:
    """Join the paragraph that ends with ctx to the text paragraph after it (notes in between stay below the result)."""
    i = find_join(text, ctx)
    if i is None:
        return text, False
    B = parse_blocks(text)
    j = i + 1
    mid = []
    while _cls(B[j].body) in ("comment", "flag"):
        mid.append(B[j]); j += 1
    merged = B[i].body.rstrip() + " " + B[j].body.lstrip()
    out = [b for b in B[:i]] + [Block(merged, B[j].tail)] + mid + B[j + 1:]
    res = ""
    for b in out:
        res += b.body + b.tail
    return res, True
