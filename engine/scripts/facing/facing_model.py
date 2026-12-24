#!/usr/bin/env python3
"""
facing_model.py --- a facing translation: paired text files, aligned by shared ids, and the book's contents list.

A facing project (`type: facing` in project.yaml) keeps each part of the text as two files in text/:

    text/01-prologue.grc.md      the original (the left page)
    text/01-prologue.en.md       the translation (the right page)

Each file is ordinary pandoc Markdown in which every paragraph (or group of paragraphs) is a fenced div with an id,
and the two files pair up by those ids:

    ::: {#1.1a}
    Τὸ τῆς φιλοσοφίας ἔργον ἔνιοί φασιν ἀπὸ βαρβάρων ἄρξαι.
    :::

A heading with an id (`# Προοίμιον {#pr}`) pairs the same way. A div may carry `.untranslated`: the other side is
then not reported as missing (the PDF leaves the space blank). Footnotes, comments (<!-- REVIEW ... -->) and
apparatus entries (`[lemma]{.lem}[^a1]` with `[^a1]: variant`) belong to one side and stay in that side's file.

contents.yaml, at the top of the project, is the book in order, any mix of:

    - chapters/introduction.md          an ordinary one-language chapter
    - facing: text/01-prologue          a facing part (the pair text/01-prologue.<left>.md + .<right>.md)
      refs: "1.1-6"
    - generate: bibliography            made at export time (also: index-locorum)

Standard library only: the app imports this file too.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

OPEN_RE = re.compile(r"^(:{3,})[ \t]*\{([^}]*)\}[ \t]*$")
BARE_OPEN_RE = re.compile(r"^(:{3,})[ \t]*[\w-]+[ \t]*$")       # ::: note (a div with only a class)
CLOSE_RE = re.compile(r"^(:{3,})[ \t]*$")
HEAD_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*\{([^}]*)\}[ \t]*$")
FM_RE = re.compile(r"\A---\n(.*?)\n(?:---|\.\.\.)[ \t]*\n", re.S)
ID_RE = re.compile(r"^[A-Za-z0-9][\w.:-]*$")

LANGS = {"grc": "Greek", "la": "Latin", "ar": "Arabic", "syc": "Syriac", "he": "Hebrew", "en": "English",
         "de": "German", "fr": "French", "it": "Italian", "es": "Spanish"}


# ------------------------------------------------------------------ project settings
def _flat_yaml(text: str) -> dict:
    out = {}
    for m in re.finditer(r"""^([A-Za-z][\w-]*):[ \t]*("(?:[^"\\]|\\.)*"|'[^']*'|[^#\n]*?)[ \t]*(?:#.*)?$""", text, re.M):
        v = m.group(2)
        if v.startswith('"'):
            try:
                v = json.loads(v)
            except ValueError:
                v = v[1:-1]
        elif v.startswith("'"):
            v = v[1:-1]
        out[m.group(1)] = v
    return out


def sectionspace_ok(v: str) -> bool:
    """A space the PDF can use between sections: up to six lines (0.75), or a measure up to 30 mm (4mm, 6pt, 0.5cm)."""
    m = re.fullmatch(r"(\d{1,2}(?:\.\d{1,3})?)\s*(mm|cm|pt|in)?", str(v or "").strip().lower())
    return bool(m) and float(m.group(1)) * {None: 5, "mm": 1, "cm": 10, "pt": 0.3528, "in": 25.4}[m.group(2)] <= 30


def settings(root: Path) -> dict:
    """The facing settings of project.yaml, with defaults: languages, names, editors and layout choices."""
    try:
        c = _flat_yaml((Path(root) / "project.yaml").read_text(encoding="utf-8"))
    except OSError:
        c = {}
    left, right = c.get("left") or "grc", c.get("right") or "en"
    return {
        "type": c.get("type") or "volume",
        "name": c.get("name") or "",
        "short-name": c.get("short-name") or "",
        "left": left, "right": right,
        "left-name": c.get("left-name") or LANGS.get(left, left),
        "right-name": c.get("right-name") or LANGS.get(right, right),
        "left-editor": c.get("left-editor") or "", "right-editor": c.get("right-editor") or "",
        "text": c.get("text") or "text",
        "bibliography": c.get("bibliography") or "library.bib",
        "csl": c.get("csl") or "",
        # layout (the Layout page writes these)
        "pages": c.get("facing-pages") or "facing",              # facing | columns
        "linenumbers": c.get("facing-linenumbers") or "left",    # left | both | none
        "ids": c.get("facing-ids") or "margin",                  # margin | inline | hidden
        "linecount": c.get("facing-linecount") or "page",        # line numbers start again: page | section | through (never)
        "lineevery": c.get("facing-lineevery") or "5",           # every how many lines there is a number
        "sectionspace": c.get("facing-sectionspace") or "small", # space between sections in the PDF: none | small | line | 0.75 (lines) | 4mm
        "titles": c.get("facing-titles") or "bold",              # a section's title in the PDF: bold | italic | bolditalic | plain
        "edges": c.get("facing-edges") or "justified",           # the PDF's text: justified | ragged
        "headers": c.get("facing-headers") or "top",             # titles and page numbers in the PDF: top | split | foot | none
        "edition": c.get("facing-edition") or "margin",          # another edition's numbers: margin | inline | hidden
        "lock-left": (c.get("facing-lock-left") or "true") != "false",
    }


# ------------------------------------------------------------------ another edition's page and line numbers
# A mark in the text where a page or line of a printed edition begins: [W 24]{.ed} (page 24), [W 24.5]{.ed} (its line 5).
# "W" is a short name for the edition; it can be left out.
ED_RE = re.compile(r"\[([^\]\[\n]+)\]\{\.ed\}")
ED_WORD_RE = re.compile(r"\u27e6([^\u27e6\u27e7\n]+)\u27e7")        # the same mark in a Word table: \u27e6W 24.5\u27e7


def ed_parts(mark: str) -> tuple[str, str, str]:
    """"W 24.5" -> ("W", "24", "5"); "24" -> ("", "24", ""); "PG 688A" -> ("PG", "688A", "")."""
    m = re.match(r"^(?:([^\d\s][^\d]*?)\s+)?(\S+?)(?:[.,:](\d+))?$", mark.strip())
    return (m.group(1) or "", m.group(2), m.group(3) or "") if m else ("", mark.strip(), "")


def ed_replace(text: str, page, line, shown: bool = False) -> str:
    """The text with each edition mark replaced by page(label) or line(number). A mark that prints nothing takes the space
    after it along, so "a [W 24.5]{.ed} b" does not get two; so does a line's number, unless it is `shown` in the text."""
    def one(m: re.Match) -> str:
        sig, pg, ln = ed_parts(m.group(2))
        new = line(ln) if ln else page(f"{sig} {pg}".strip())
        if not new or (ln and not shown):
            return m.group(1) + new + ("" if m.group(1) else m.group(3))
        return m.group(1) + new + m.group(3)
    return re.sub(r"( ?)" + ED_RE.pattern + r"( ?)", one, text)


def row_range(rows: list, first: str = "", last: str = "") -> list:
    """The rows from section `first` to section `last` (both included; empty: from the start, to the end)."""
    ids = [r.id for r in rows]
    for x in (first, last):
        if x and x not in ids:
            raise ValueError(f"there is no section {x}")
    a, b = ids.index(first) if first else 0, ids.index(last) if last else len(ids) - 1
    if a > b:
        raise ValueError(f"section {last} comes before section {first}")
    return rows[a:b + 1]


def only_blocks(side: "Side", keep: set) -> str:
    """The side file's text without the blocks that are not in `keep`."""
    lines = list(side.lines)
    for b in reversed(side.blocks):
        if b.id not in keep:
            del lines[b.start:b.end]
    return "\n".join(lines) + "\n"


def is_facing(root: Path) -> bool:
    return settings(root)["type"] == "facing"


# ------------------------------------------------------------------ one side file
@dataclass
class Block:
    id: str
    kind: str                    # p (a div) | h (a heading)
    text: str                    # the div's inner Markdown, or the heading's text
    classes: list = field(default_factory=list)
    level: int = 0
    start: int = 0               # line span in the file: [start, end)
    end: int = 0

    @property
    def untranslated(self) -> bool:
        return "untranslated" in self.classes


def _attrs(s: str) -> tuple[str, list]:
    ident = re.search(r"#([^\s}]+)", s)
    return (ident.group(1) if ident else ""), re.findall(r"(?:^|\s)\.([\w-]+)", s)


@dataclass
class Side:
    path: Path
    lines: list                  # the file's lines, without line ends
    meta: dict
    blocks: list

    @property
    def ids(self) -> list:
        return [b.id for b in self.blocks]

    def get(self, bid: str) -> Block | None:
        return next((b for b in self.blocks if b.id == bid), None)

    def text(self) -> str:
        return "\n".join(self.lines) + ("\n" if self.lines else "")


def parse_text(text: str, path: Path | None = None) -> Side:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    meta = {}
    i = 0
    m = FM_RE.match(text)
    if m:
        meta = _flat_yaml(m.group(1))
        i = m.group(0).count("\n")
    blocks: list[Block] = []
    in_comment = False
    while i < len(lines):
        ln = lines[i]
        if in_comment:
            in_comment = "-->" not in ln
            i += 1
            continue
        if ln.lstrip().startswith("<!--") and "-->" not in ln:
            in_comment = True
            i += 1
            continue
        h = HEAD_RE.match(ln)
        if h:
            ident, cls = _attrs(h.group(3))
            if ident:
                blocks.append(Block(ident, "h", h.group(2), cls, len(h.group(1)), i, i + 1))
            i += 1
            continue
        o = OPEN_RE.match(ln)
        if o:
            ident, cls = _attrs(o.group(2))
            depth, j, com = 1, i + 1, False
            while j < len(lines):                           # find the matching close, minding nested divs and comments
                x = lines[j]
                if com:
                    com = "-->" not in x
                elif x.lstrip().startswith("<!--") and "-->" not in x:
                    com = True
                elif OPEN_RE.match(x) or BARE_OPEN_RE.match(x):
                    depth += 1
                elif CLOSE_RE.match(x):
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if ident:
                inner = "\n".join(lines[i + 1:j]).strip("\n")
                blocks.append(Block(ident, "p", inner, cls, 0, i, min(j, len(lines) - 1) + 1))
            i = j + 1
            continue
        i += 1
    return Side(Path(path) if path else Path(), lines, meta, blocks)


def read_side(path: Path) -> Side:
    p = Path(path)
    try:
        return parse_text(p.read_text(encoding="utf-8"), p)
    except OSError:
        return Side(p, [], {}, [])


def set_block(side: Side, bid: str, new_text: str) -> str:
    """The file's text with block `bid`'s content replaced (a heading: its text). Everything else is left as it is."""
    b = side.get(bid)
    if not b:
        raise KeyError(bid)
    lines = list(side.lines)
    if b.kind == "h":
        old = lines[b.start]
        h = HEAD_RE.match(old)
        lines[b.start] = f"{h.group(1)} {new_text.strip()} {{{h.group(3)}}}"
    else:
        body = new_text.strip("\n").split("\n") if new_text.strip() else []
        lines[b.start + 1:b.end - 1] = body
    return "\n".join(lines) + "\n"


def insert_block(side: Side, bid: str, after: str | None, text: str = "", classes: tuple = ()) -> str:
    """The file's text with a new div `bid` added after block `after` (None: before the first block, or at the end
    of an empty file)."""
    lines = list(side.lines)
    attr = "#" + bid + "".join(" ." + c for c in classes)
    new = [f"::: {{{attr}}}"] + (text.strip("\n").split("\n") if text.strip() else []) + [":::"]
    if after and side.get(after):
        at = side.get(after).end
        new = [""] + new
    elif side.blocks:
        at = side.blocks[0].start
        new = new + [""]
    else:
        at = len(lines)
        new = ([""] if lines and lines[-1].strip() else []) + new
    lines[at:at] = new
    return "\n".join(lines) + "\n"


def remove_block(side: Side, bid: str) -> str:
    b = side.get(bid)
    if not b:
        raise KeyError(bid)
    lines = list(side.lines)
    end = b.end + (1 if b.end < len(lines) and not lines[b.end].strip() else 0)
    del lines[b.start:end]
    return "\n".join(lines) + "\n"


def set_classes(side: Side, bid: str, classes: list) -> str:
    b = side.get(bid)
    if not b or b.kind != "p":
        raise KeyError(bid)
    lines = list(side.lines)
    o = OPEN_RE.match(lines[b.start])
    lines[b.start] = f"{o.group(1)} {{{'#' + bid + ''.join(' .' + c for c in classes)}}}"
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ a pair
@dataclass
class Row:
    id: str
    kind: str
    left: Block | None
    right: Block | None

    @property
    def missing(self) -> str | None:
        """'left' or 'right' when that side has no block and the other is not marked untranslated."""
        if self.left and not self.right and not self.left.untranslated:
            return "right"
        if self.right and not self.left and not self.right.untranslated:
            return "left"
        return None


def part_files(root: Path, part: str, st: dict | None = None) -> tuple[Path, Path]:
    """text/01-prologue -> (text/01-prologue.grc.md, text/01-prologue.en.md). `part` may be the bare stem."""
    st = st or settings(root)
    rel = part if "/" in part else f"{st['text']}/{part}"
    return Path(root) / f"{rel}.{st['left']}.md", Path(root) / f"{rel}.{st['right']}.md"


def align(left: Side, right: Side) -> list[Row]:
    """Both sides' blocks in one order: the left side's, with blocks only on the right put after the block they
    follow there."""
    order = list(left.ids)
    seen = set(order)
    prev = None
    for bid in right.ids:
        if bid not in seen:
            at = order.index(prev) + 1 if prev in seen else 0
            # after any right-only blocks already put there
            while at < len(order) and order[at] not in left.ids:
                at += 1
            order.insert(at, bid)
            seen.add(bid)
        prev = bid
    rows = []
    for bid in order:
        lb, rb = left.get(bid), right.get(bid)
        rows.append(Row(bid, (lb or rb).kind, lb, rb))
    return rows


def pair(root: Path, part: str) -> tuple[Side, Side, list[Row]]:
    lf, rf = part_files(root, part)
    left, right = read_side(lf), read_side(rf)
    return left, right, align(left, right)


def status(root: Path, part: str) -> dict:
    """What the Contents list shows for a part: how many rows miss a side, and a word for it. A row whose only side is
    still empty misses nothing yet (a new project's first paragraph): there is no text to match."""
    left, right, rows = pair(root, part)
    st = settings(root)
    ml = sum(1 for r in rows if r.missing == "left" and r.right.text.strip())
    mr = sum(1 for r in rows if r.missing == "right" and r.left.text.strip())
    if not left.blocks and not right.blocks:
        word = "Empty"
    elif not right.blocks:
        word = f"{st['left-name']} only"
    elif not left.blocks:
        word = f"{st['right-name']} only"
    elif ml + mr:
        word = f"{ml + mr} missing"
    else:
        word = "Both sides"
    paras = [r for r in rows if r.kind == "p"]
    fl = sum(1 for r in paras if filled(r.left) or (r.right and r.right.untranslated))
    fr = sum(1 for r in paras if filled(r.right) or (r.left and r.left.untranslated))
    return {"rows": len(rows), "missing_left": ml, "missing_right": mr, "status": word, "paras": len(paras),
            "filled_left": fl, "filled_right": fr,
            "title_left": left.meta.get("title") or "", "title_right": right.meta.get("title") or ""}


def next_id(ids: list, after: str | None) -> str:
    """A fresh id to put after `after`: 1.3 -> 1.3a; 1.3a -> 1.3b (when free); else after-2, after-3..."""
    taken = set(ids)
    if not after:
        n = 1
        while str(n) in taken:
            n += 1
        return str(n)
    m = re.match(r"^(.*?)([a-z])$", after)
    if m and m.group(2) != "z":
        c = m.group(1) + chr(ord(m.group(2)) + 1)
        if c not in taken:
            return c
    if after + "a" not in taken and not re.search(r"[a-z]$", after):
        return after + "a"
    n = 2
    while f"{after}-{n}" in taken:
        n += 1
    return f"{after}-{n}"


# ------------------------------------------------------------------ section titles
# A section may open with a title: its first paragraph, when that paragraph is all bold (**On faith**). The rest is
# the body, one or more paragraphs. The PDF sets the title in bold on its own line, the body after it.
TITLE_RE = re.compile(r"\A\*\*(?!\s)((?:[^*\n]|\*(?!\*)|\*(?=\*\*(?!\*)))+?)\*\*[ \t]*(?:\n[ \t]*\n|\Z)")


def split_title(text: str) -> tuple[str, str]:
    """A block's text -> (title, body). No title: ("", text)."""
    t = text.strip("\n")
    m = TITLE_RE.match(t)
    if not m:
        return "", t
    return m.group(1).strip(), t[m.end():].strip("\n")


def join_title(title: str, body: str) -> str:
    title = re.sub(r"\s+", " ", (title or "")).strip()
    body = (body or "").strip("\n")
    if not title:
        return body
    return f"**{title}**" + ("\n\n" + body if body else "")


def paragraphs(body: str) -> list[str]:
    """A body's paragraphs (blank-line separated); a comment thread stays with the paragraph before it."""
    out: list[str] = []
    for chunk in re.split(r"\n[ \t]*\n", body.strip("\n")):
        if not chunk.strip():
            continue
        if out and (chunk.lstrip().startswith("<!--") or chunk.startswith("    ") or chunk.startswith("\t")):
            out[-1] += "\n\n" + chunk
        else:
            out.append(chunk)
    return out


# ------------------------------------------------------------------ sections from a text with numbers
# "**1\. On faith**  We believe…", "1. We believe…", "§ 3 …", "[4] …", "## 5. On X": a number at the start of a
# paragraph begins a section with that id; paragraphs without one belong to the section before.
_NUM = r"(?:§\s*)?\\?\[?(?P<n>\d{1,4}(?:[.:]\d{1,4})*[a-z]?|App(?:endix|\.)?\s+[IVXL]+\b)\\?\]?\\?[.):]?"
SEC_BOLD_RE = re.compile(r"\A\*\*\s*" + _NUM + r"[ \t]*(?P<t>(?:[^*\n]|\*(?!\*)|\*(?=\*\*(?!\*)))*?)\s*\*\*(?!\*)[ \t]*(?:\\\n|[ \t]{2,}\n|\n|\Z|(?<=\*\*)[ \t]*(?=\S))", re.S)
SEC_HEAD_RE = re.compile(r"\A#{1,6}[ \t]+" + _NUM + r"[ \t]*(?P<t>[^\n{]*?)[ \t]*(?:\{[^}\n]*\})?[ \t]*(?:\n|\Z)")
SEC_PLAIN_RE = re.compile(r"\A" + _NUM + r"(?:[ \t]+|\Z)(?=\S|\Z)")
SEC_BOLDNUM_RE = re.compile(r"\A\*\*\s*" + _NUM + r"\s*\*\*[ \t]*")
_TITLE_ONLY_RE = re.compile(r"\A\*\*(?!\s)((?:[^*\n]|\*(?!\*)|\*(?=\*\*(?!\*)))+?)\*\*[ \t]*(?:\\\n|[ \t]{2,}\n|\n|\Z)")


def _clean_id(n: str) -> str:
    n = re.sub(r"\s+", " ", n.replace("\\", "").strip("*§#_ \t."))
    return re.sub(r"[^\w.:-]", "", n.replace(" ", "-"))


def sections_from_markdown(md: str) -> list[dict]:
    """[{id, title, body}] from a text whose sections are numbered (front matter dropped). Empty when fewer than two
    paragraphs carry a number (the text is then not numbered, and its paragraphs are taken as they come)."""
    md = FM_RE.sub("", md.replace("\r\n", "\n"), count=1)
    out: list[dict] = []
    numbered = 0
    for para in re.split(r"\n[ \t]*\n", md.strip("\n")):
        p = para.strip("\n")
        if not p.strip():
            continue
        sec = None
        for rx in (SEC_BOLD_RE, SEC_HEAD_RE):
            m = rx.match(p)
            if m:
                sec = (m.group("n"), m.group("t").strip().rstrip(".") if m.group("t") else "", p[m.end():].strip())
                break
        if not sec:
            m = SEC_BOLDNUM_RE.match(p) or SEC_PLAIN_RE.match(p)
            if m and not re.match(r"\A\d{3,4}\b", p) or (m and SEC_BOLDNUM_RE.match(p)):    # (a year is not a number)
                rest = p[m.end():].strip()
                t = _TITLE_ONLY_RE.match(rest)
                sec = (m.group("n"), t.group(1).strip().rstrip(".") if t else "", rest[t.end():].strip() if t else rest)
        if sec:
            numbered += 1
            n, title, body = sec
            if title.endswith("*") and title.count("*") % 2:          # "On *enypostaton*" kept whole
                pass
            out.append({"id": _clean_id(n), "title": title, "body": body})
        elif out:
            out[-1]["body"] = (out[-1]["body"] + "\n\n" + p).strip("\n")
        else:
            out.append({"id": "", "title": "", "body": p})           # text before the first number
    if numbered < 2:
        return []
    # a lone heading line ("**On faith**" as the whole first paragraph of a body) is the title
    for s in out:
        if not s["title"]:
            t, b = split_title(s["body"])
            if t:
                s["title"], s["body"] = t, b
    return out


def sections_from_table(md: str, want: list[str]) -> tuple[list[dict], str]:
    """A pipe table with a column of numbers (§, No., #) -> ([{id, text}], the column used). `want`: header words
    that name the column to take (the side's language name and code); else the first other column."""
    rows = [ln for ln in md.replace("\r\n", "\n").split("\n") if ln.strip().startswith("|")]
    if len(rows) < 3:
        return [], ""
    cells = lambda ln: [c.strip() for c in ln.strip().strip("|").split("|")]     # noqa: E731
    head = cells(rows[0])
    body = [cells(r) for r in rows[1:] if not re.match(r"^\|?[\s:|-]+\|?$", r.strip())]
    if not body:
        return [], ""
    numcol = next((i for i, h in enumerate(head) if h.lower().strip(".") in ("§", "#", "no", "nr", "n", "id", "section", "sect", "par")), None)
    if numcol is None:
        numcol = next((i for i in range(len(head)) if sum(1 for r in body if i < len(r) and re.match(r"^\S{1,12}$", r[i])) >= 0.8 * len(body)), None)
    if numcol is None:
        return [], ""
    wl = [w.lower() for w in want if w]
    col = next((i for i, h in enumerate(head) if i != numcol and h.lower() in wl), None)
    if col is None:
        col = next((i for i in range(len(head)) if i != numcol), None)
    if col is None:
        return [], ""
    out = []
    for r in body:
        if numcol < len(r) and col < len(r) and r[numcol]:
            out.append({"id": _clean_id(r[numcol].strip("§ ").strip()), "text": r[col]})
    return out, head[col]


def set_id(side: Side, old: str, new: str) -> str:
    """The file's text with block `old` renamed `new` (its other attributes kept)."""
    b = side.get(old)
    if not b:
        raise KeyError(old)
    lines = list(side.lines)
    lines[b.start] = re.sub(r"#" + re.escape(old) + r"(?=[\s}])", "#" + new, lines[b.start], count=1)
    return "\n".join(lines) + "\n"


def filled(b: "Block | None") -> bool:
    """A block with words in it. A section's title alone does not count: the text under it is still to write
    (a bold first line or ## headings inside the section). A heading row counts when it has words."""
    if not b:
        return False
    t = b.text if b.kind == "h" else re.sub(r"(?m)^#{1,6}[ \t].*$", "", split_title(b.text)[1])
    return bool(re.sub(r"<!--.*?-->|\s", "", t, flags=re.S))


# ------------------------------------------------------------------ contents.yaml
@dataclass
class Entry:
    kind: str                    # chapter | facing | generate
    target: str                  # chapters/introduction.md | text/01-prologue | bibliography
    extra: dict = field(default_factory=dict)

    @property
    def chapter_id(self) -> str:
        return Path(self.target).stem if self.kind == "chapter" else ""

    @property
    def part(self) -> str:
        return self.target if self.kind == "facing" else ""

    @property
    def stem(self) -> str:
        return Path(self.target).name


GENERATED = {"bibliography": "Bibliography", "index-locorum": "Index locorum"}


def contents_file(root: Path) -> Path:
    return Path(root) / "contents.yaml"


def read_contents(root: Path) -> list[Entry]:
    try:
        text = contents_file(root).read_text(encoding="utf-8")
    except OSError:
        return []
    return parse_contents(text)


def _scalar(v: str) -> str:
    v = re.sub(r"\s+#.*$", "", v.strip()) if not v.strip().startswith(('"', "'")) else v.strip()
    if v.startswith('"'):
        try:
            return json.loads(v)
        except ValueError:
            return v.strip('"')
    if v.startswith("'"):
        return v.strip("'")
    return v


def parse_contents(text: str) -> list[Entry]:
    out: list[Entry] = []
    for ln in text.split("\n"):
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        m = re.match(r"^-\s+(?:(facing|generate|chapter):\s*)?(.+?)\s*$", ln)
        if m:
            kind = m.group(1) or "chapter"
            out.append(Entry(kind, _scalar(m.group(2))))
            continue
        m = re.match(r"^\s+([\w-]+):\s*(.*)$", ln)
        if m and out:
            out[-1].extra[m.group(1)] = _scalar(m.group(2))
    return out


def dump_contents(entries: list[Entry]) -> str:
    lines = ["# contents.yaml: the book, in order. A plain path is a one-language chapter; facing: names a pair of files",
             "# (<name>.<left>.md + <name>.<right>.md); generate: is made at export time (bibliography, index-locorum)."]
    for e in entries:
        lines.append(f"- {e.target}" if e.kind == "chapter" else f"- {e.kind}: {e.target}")
        for k, v in e.extra.items():
            lines.append(f"  {k}: {json.dumps(str(v), ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def write_contents(root: Path, entries: list[Entry]) -> None:
    contents_file(root).write_text(dump_contents(entries), encoding="utf-8")


def part_title(root: Path, e: Entry) -> str:
    """A facing part's name in lists: its refs and its translation-side title, e.g. '1.1-6 Prologue'."""
    lf, rf = part_files(root, e.target)
    r, l_ = read_side(rf), read_side(lf)
    t = e.extra.get("title") or r.meta.get("title") or l_.meta.get("title") or e.stem
    refs = e.extra.get("refs") or ""
    return f"{refs} {t}".strip()


# ------------------------------------------------------------------ links from the commentary
LINK_RE = re.compile(r"\[([^\]]*)\]\(#([^)\s]+)\)")


def all_ids(root: Path) -> dict:
    """id -> part, for every block on either side of every facing part."""
    out = {}
    for e in read_contents(root):
        if e.kind == "facing":
            left, right, rows = pair(root, e.target)
            for r in rows:
                out.setdefault(r.id, e.target)
    return out


def check_links(root: Path, chapters_dir: Path | None = None) -> list[dict]:
    """Every link to a paragraph id in the one-language chapters, and whether it still points somewhere."""
    ids = all_ids(root)
    out = []
    for e in read_contents(root):
        if e.kind != "chapter":
            continue
        p = Path(root) / e.target
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        for n, ln in enumerate(text.split("\n"), 1):
            for m in LINK_RE.finditer(ln):
                tid = m.group(2)
                if not re.match(r"^\d", tid) and tid not in ids:
                    continue                                   # a link to a heading or a figure, not to the text
                out.append({"chapter": e.target, "line": n, "id": tid, "text": m.group(1), "ok": tid in ids,
                            "part": ids.get(tid, "")})
    return out


if __name__ == "__main__":
    import sys
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    for e in read_contents(root):
        if e.kind == "facing":
            print("facing ", e.target, status(root, e.target))
        else:
            print(e.kind.ljust(8), e.target)
    bad = [x for x in check_links(root) if not x["ok"]]
    for x in bad:
        print(f"broken link: {x['chapter']}:{x['line']} -> #{x['id']}")
