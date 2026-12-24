#!/usr/bin/env python3
"""
Merge a returned .docx (a co-editor's or a co-author's review copy) back into a
chapter's master markdown, WITHOUT flattening the markdown's structure:

  1. Word comment threads become `<!-- REVIEW -->` blocks, and
  2. (optionally) tracked-changes text edits are applied in place.

Structure-aware: the chapter markdown keeps each paragraph's footnote
definitions directly beneath it (`[^key]: ...` lines, descriptive keys,
`@citekey` citations), which a pandoc docx->markdown round trip would
throw away (pandoc puts all notes at the end, numbered). So this script
never regenerates the chapter from the docx. It reads the docx only to
find out WHAT was said and WHERE, and edits the existing markdown.

Handles:
  - reply-threading (Word's "Reply" button chains comments together via
    word/commentsExtended.xml's w15:paraId/w15:paraIdParent)
  - paragraph-level placement: the FULL text of the docx paragraph a
    comment starts in is matched against the markdown paragraphs (so
    short anchors like "the" or "challenge" no longer get lost), with
    the anchored phrase used only as a fallback
  - footnote-aware placement: a comment on body text goes AFTER the
    paragraph's footnote block, not between the paragraph and its
    notes. A comment made INSIDE a footnote (Google Docs allows this,
    Word does not) lands directly under that `[^key]:` definition and is
    labelled with the key. A comment anchored on a footnote's reference
    marker (what comments.lua produces) is placed under that footnote's
    definition too.
  - never inserts inside an existing `<!-- ... -->` block or the YAML
    frontmatter (previously a comment could land in the middle of an
    HTML comment and break it)
  - comments Word marked "resolved" (marked done in the inserted block
    instead of silently dropped)
  - tracked changes (w:ins / w:del, body and footnotes): located in the
    markdown by aligning the docx paragraph with the markdown paragraph
    (markup, smart punctuation, footnote markers and resolved citations
    are ignored for the alignment), then applied to the raw markdown
    text. Anything that can't be applied safely -- the paragraph
    drifted, or the span crosses a footnote reference / editorial
    comment span -- is NOT forced: it is left as a `<!-- CHANGE ... -->`
    block for you to apply by hand.

Usage:
    python3 scripts/roundtrip/extract_comments.py \\
        --docx path/to/returned.docx \\
        --md chapters/06-ellison-platonists.md \\
        --out chapters/06-ellison-platonists_reviewed.md
        [--no-apply-changes]     # comments only, leave tracked changes alone

Unplaced comments (paragraph not found above a similarity threshold) are
appended in an "Unplaced review comments" section at the end of the
output file rather than silently dropped -- check that section by hand.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

if __name__ == "__main__":      # run as a script: modules that `import extract_comments` must get THIS module, not a second copy
    _sys.modules.setdefault("extract_comments", _sys.modules["__main__"])

import argparse
import copy
import bisect
import difflib
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "w15": "http://schemas.microsoft.com/office/word/2012/wordml",
}
FN_MARK = "\ue000"   # stands in for a footnote reference inside DocPara text
PG_MARK = "\ue001"   # stands in for a page-number field (PAGEREF, see style/filters/pageref.lua): its cached number is not text
W14_PARAID = "{http://schemas.microsoft.com/office/word/2010/wordml}paraId"

SIMILARITY_THRESHOLD = 0.75
# Below this many characters, a coverage-score fuzzy match is unreliable
# (a short anchor like "the" or "challenge" scores near-perfect coverage
# against almost any paragraph that happens to contain that word). Short
# anchors are only placed via an exact case-insensitive substring search.
MIN_FUZZY_ANCHOR_LEN = 20
# Full-paragraph match (docx paragraph vs markdown paragraph): Dice
# coefficient over word 3-grams.
PARA_MATCH_THRESHOLD = 0.55
LOW_CONFIDENCE = 0.75


# ---------------------------------------------------------------------------
# Word side
# ---------------------------------------------------------------------------

@dataclass
class DocPara:
    story: str                       # "body" | "footnote" | "endnote"
    note_id: str | None
    segments: list = field(default_factory=list)  # (kind, text, author, date)
    # layout facts, used by untracked_edits.py to skip paragraphs that are
    # generated or structured differently from the markdown's own paragraphs
    style: str = ""                  # w:pStyle, e.g. "Body Text", "Compact", "Bibliography"
    in_table: bool = False
    listed: bool = False             # carries list numbering (w:numPr)
    align: str = ""                  # w:jc ("center", "both", ...), direct or from its style
    refs: list = field(default_factory=list)   # footnote ids referenced from this (body) paragraph
    mark_del: tuple | None = None    # (author, date) when the paragraph MARK is a tracked deletion (the paragraph joins the next)

    def add(self, kind: str, text: str, author: str = "", date: str = ""):
        if not text:
            return
        if self.segments:
            k, t, a, d = self.segments[-1]
            if k == kind and a == author and d == date:
                self.segments[-1] = (k, t + text, a, d)
                return
        self.segments.append((kind, text, author, date))

    @property
    def old(self) -> str:  # text as it was BEFORE the tracked changes
        return "".join(t for k, t, _, _ in self.segments if k in ("eq", "del"))

    @property
    def new(self) -> str:  # text with every tracked change accepted
        return "".join(t for k, t, _, _ in self.segments if k in ("eq", "ins"))

    @property
    def has_changes(self) -> bool:
        return self.mark_del is not None or any(k != "eq" for k, _, _, _ in self.segments)


@dataclass
class DocModel:
    paras: list = field(default_factory=list)          # every DocPara, all stories
    note_order: list = field(default_factory=list)     # footnote ids, order of reference in the body
    note_inserted: set = field(default_factory=set)    # footnotes whose reference was inserted with Track Changes

    def note_paras(self, note_id: str, story: str = "footnote") -> list:
        return [p for p in self.paras if p.story == story and p.note_id == note_id]

    def note_new(self, note_id: str) -> str:
        return " ".join(p.new for p in self.note_paras(note_id)).strip()


@dataclass
class CommentNode:
    comment_id: str
    author: str
    initials: str
    date: str
    text: str
    para_id: str | None = None
    para_id_parent: str | None = None
    done: bool = False
    anchor_text: str = ""
    doc_position: int = -1  # index of this comment's commentRangeStart, in document order
    story: str = "body"      # where the range starts: body | footnote | endnote
    note_id: str | None = None      # footnote id, when story == "footnote"
    ref_note_ids: list = field(default_factory=list)  # footnote refs inside the range (body)
    para: DocPara | None = None      # the docx paragraph the range starts in
    pre_text: str = ""               # that paragraph's text before the range (changes accepted): which time the words occur
    replies: list["CommentNode"] = field(default_factory=list)


def qn(tag):
    prefix, local = tag.split(":")
    return f"{{{NS[prefix]}}}{local}"


def load_xml(z: zipfile.ZipFile, name: str):
    try:
        return etree.fromstring(z.read(name))
    except KeyError:
        return None


_LIST_GLYPH_RE = re.compile(r"^([\u2022\u2013\u25e6]|\d+\.)\t")
_BULLETS_MD = ("*", "-", "+")


def _comment_para(p) -> tuple[str, str | None, int]:
    """One comment paragraph -> (text, list kind, nesting level). Line breaks (w:br) and tabs inside the paragraph
    are kept; a list item -- a real Word list (w:numPr), or the paragraph thread_comments.py writes for a markdown
    list item (hanging indent, glyph, tab) -- comes back as its markdown marker ("* ", "    - ", "1. ")."""
    parts = []
    for el in p.iter():
        if el.tag == qn("w:t"):
            parts.append(el.text or "")
        elif el.tag == qn("w:br") and el.get(qn("w:type")) in (None, "textWrapping"):
            parts.append("\n")
        elif el.tag == qn("w:tab") and el.getparent() is not None and el.getparent().tag == qn("w:r"):
            parts.append("\t")
    text = "".join(parts)
    ppr = p.find(qn("w:pPr"))
    level, kind = 0, None
    if ppr is not None:
        num = ppr.find(qn("w:numPr"))
        ind = ppr.find(qn("w:ind"))
        m = _LIST_GLYPH_RE.match(text)
        if num is not None and (num.find(qn("w:numId")) is None or num.find(qn("w:numId")).get(qn("w:val")) != "0"):
            il = num.find(qn("w:ilvl"))
            level = int(il.get(qn("w:val"))) if il is not None and (il.get(qn("w:val")) or "").isdigit() else 0
            kind = "bullet"
        elif m and ind is not None and (ind.get(qn("w:hanging")) or ind.get(qn("w:firstLine")) is None):
            left = int(ind.get(qn("w:left")) or 0)
            level = max(0, round(left / 360) - 1)
            kind = "ordered" if m.group(1)[0].isdigit() else "bullet"
            text = ("%s " % m.group(1) if kind == "ordered" else "") + text[m.end():]
    return text, kind, level


def _comment_text(c) -> str:
    """The text of a w:comment as markdown: paragraphs, line breaks, and lists survive."""
    out, prev, first = [], None, True
    for p in c.findall(qn("w:p"), NS):
        text, kind, level = _comment_para(p)
        if kind == "ordered":
            marker = "    " * level + text.split(" ", 1)[0] + " "
            text = text.split(" ", 1)[1] if " " in text else ""
            line = marker + text
        elif kind == "bullet":
            line = "    " * level + (_BULLETS_MD[min(level, 2)] if level else "*") + " " + text
        else:
            line = text
        if not first:
            # consecutive list items: one newline; around a list a blank line (markdown needs it);
            # between ordinary paragraphs a single newline, as before
            out.append("\n" if (kind and prev) or (not kind and not prev) else "\n\n")
        out.append(line)
        prev, first = kind, False
    return "".join(out).strip()


def parse_comments(z: zipfile.ZipFile) -> dict[str, CommentNode]:
    comments_xml = load_xml(z, "word/comments.xml")
    if comments_xml is None:
        return {}

    nodes: dict[str, CommentNode] = {}
    for c in comments_xml.findall(qn("w:comment"), NS):
        cid = c.get(qn("w:id"))
        author = c.get(qn("w:author")) or "Unknown"
        initials = c.get(qn("w:initials")) or "".join(w[0] for w in author.split()[:2]).upper()
        date = c.get(qn("w:date")) or ""
        text = _comment_text(c)
        nodes[cid] = CommentNode(comment_id=cid, author=author, initials=initials, date=date, text=text)

    # commentsExtended.xml carries the paraId-based reply-threading and
    # the "resolved" (done) flag; not every docx that has comments.xml
    # will have this part (older Word versions omit it).
    ext_xml = load_xml(z, "word/commentsExtended.xml")
    para_id_to_comment = {}
    if ext_xml is not None:
        # commentsExtended entries are keyed by the *paragraph* paraId
        # inside comments.xml, which we recover by re-walking comments.xml
        # paragraphs for their w14:paraId attribute.
        for c_elm in comments_xml.findall(qn("w:comment"), NS):
            cid = c_elm.get(qn("w:id"))
            for p in c_elm.findall(qn("w:p"), NS):
                pid = p.get(W14_PARAID)
                if pid:
                    para_id_to_comment[pid] = cid

        for ex in ext_xml.findall(qn("w15:commentEx"), NS):
            pid = ex.get(qn("w15:paraId"))
            parent_pid = ex.get(qn("w15:paraIdParent"))
            done = ex.get(qn("w15:done")) == "1"
            cid = para_id_to_comment.get(pid)
            if cid and cid in nodes:
                nodes[cid].para_id = pid
                nodes[cid].para_id_parent = parent_pid
                nodes[cid].done = done

    return nodes


def _parent_chain(el) -> tuple:
    """Local names of el's parent and grandparent, e.g. ("pPr", "p")."""
    par = el.getparent()
    gp = par.getparent() if par is not None else None
    return (etree.QName(par).localname if par is not None and isinstance(par.tag, str) else "",
            etree.QName(gp).localname if gp is not None and isinstance(gp.tag, str) else "")


def _in_section_number(el) -> bool:
    run = el.getparent()
    st = run.find(qn("w:rPr") + "/" + qn("w:rStyle")) if run is not None and run.tag == qn("w:r") else None
    return st is not None and st.get(qn("w:val")) == "SectionNumber"


def _walk_story(root, story: str, nodes: dict[str, CommentNode], model: DocModel, position: int) -> int:
    """One pass over a story part (document.xml, footnotes.xml, endnotes.xml):
    collects every paragraph's text (split into untouched / inserted /
    deleted segments), comment anchors, and -- for the body -- the order
    in which footnotes are referenced. Returns the running comment position."""
    para_stack: list[DocPara] = []
    ins_stack: list[tuple[str, str]] = []
    del_stack: list[tuple[str, str]] = []
    open_ids: dict[str, list[str]] = {}
    pending_start: list[str] = []      # range started outside any paragraph
    cur_note: str | None = None
    skip_note = False
    tbl_depth = 0
    fields: list[dict] = []            # open complex fields (w:fldChar begin .. end), innermost last

    for event, el in etree.iterwalk(root, events=("start", "end")):
        if not isinstance(el.tag, str):
            continue
        tag = etree.QName(el).localname

        if event == "end":
            if tag == "p" and para_stack:
                para_stack.pop()
            elif tag in ("ins", "moveTo") and ins_stack:
                ins_stack.pop()
            elif tag in ("del", "moveFrom") and del_stack:
                del_stack.pop()
            elif tag in ("footnote", "endnote"):
                cur_note, skip_note = None, False
            elif tag == "tbl":
                tbl_depth = max(0, tbl_depth - 1)
            continue

        # ---- start events ----
        if tag in ("footnote", "endnote") and story in ("footnote", "endnote"):
            cur_note = el.get(qn("w:id"))
            skip_note = el.get(qn("w:type")) in ("separator", "continuationSeparator", "continuationNotice")
        elif tag == "tbl":
            tbl_depth += 1
        elif tag == "fldChar":
            ftype = el.get(qn("w:fldCharType"))
            if ftype == "begin":
                fields.append({"instr": "", "sep": False, "page": False})
            elif ftype == "separate" and fields:
                fields[-1]["sep"] = True
            elif ftype == "end" and fields:
                done = fields.pop()
                # one mark per OUTERMOST page field; "5" "-" "7" as two fields reads as one mark
                if done["page"] and not any(f["page"] for f in fields) and para_stack and not skip_note:
                    para = para_stack[-1]
                    last = para.segments[-1] if para.segments else None
                    if last and last[0] == "eq" and last[1].endswith(PG_MARK + "\u2013"):
                        para.segments[-1] = (last[0], last[1][:-1], last[2], last[3])
                    else:
                        para.add("eq", PG_MARK)
        elif tag == "instrText" and fields:
            fields[-1]["instr"] += el.text or ""
            if re.match(r"\s*(?:PAGEREF|IF)\b", fields[-1]["instr"], re.I):
                fields[-1]["page"] = True
        elif tag == "pStyle" and para_stack:
            para_stack[-1].style = el.get(qn("w:val")) or ""
        elif tag == "numPr" and para_stack:
            para_stack[-1].listed = True
        elif tag == "jc" and para_stack and _parent_chain(el) == ("pPr", "p"):
            para_stack[-1].align = el.get(qn("w:val")) or ""
        elif tag == "p":
            para = DocPara(story=story, note_id=cur_note, in_table=tbl_depth > 0)
            if not skip_note:
                model.paras.append(para)
            para_stack.append(para)
            for cid in pending_start:
                if cid in nodes:
                    nodes[cid].para = para
            pending_start = []
        elif tag in ("ins", "moveTo"):
            ins_stack.append((el.get(qn("w:author")) or "", el.get(qn("w:date")) or ""))
        elif tag in ("del", "moveFrom"):
            del_stack.append((el.get(qn("w:author")) or "", el.get(qn("w:date")) or ""))
            if _parent_chain(el) == ("rPr", "pPr") and para_stack:
                para_stack[-1].mark_del = (el.get(qn("w:author")) or "", el.get(qn("w:date")) or "")
        elif tag == "commentRangeStart":
            cid = el.get(qn("w:id"))
            open_ids[cid] = []
            if cid in nodes:
                node = nodes[cid]
                node.doc_position = position
                position += 1
                node.story = story
                node.note_id = cur_note
                if para_stack:
                    node.para = para_stack[-1]
                    node.pre_text = para_stack[-1].new
                else:
                    pending_start.append(cid)
        elif tag == "commentRangeEnd":
            cid = el.get(qn("w:id"))
            if cid in open_ids and cid in nodes:
                nodes[cid].anchor_text = "".join(open_ids.pop(cid)).strip()
        elif tag == "footnoteReference" and story == "body":
            rid = el.get(qn("w:id"))
            if rid not in model.note_order:
                model.note_order.append(rid)
            if para_stack:
                para_stack[-1].refs.append(rid)
            for cid in open_ids:
                if cid in nodes:
                    nodes[cid].ref_note_ids.append(rid)
            # a private-use marker in the paragraph text, so a tracked change that
            # adds or removes a footnote reference can be recognised (and left for
            # a human) instead of silently applied around the reference
            if del_stack:
                kind, (author, date) = "del", del_stack[-1]
            elif ins_stack:
                kind, (author, date) = "ins", ins_stack[-1]
            else:
                kind, (author, date) = "eq", ("", "")
            if kind == "ins":
                model.note_inserted.add(rid)
            if para_stack and not skip_note:
                para_stack[-1].add(kind, FN_MARK, author, date)
        elif tag in ("t", "delText", "tab", "br", "noBreakHyphen"):
            if tag in ("t", "delText"):
                text = el.text or ""
            elif tag == "tab":
                text = "\t"
            elif tag == "br":
                text = " "
            else:
                text = "-"
            if not text:
                continue
            if any(f["page"] and f["sep"] for f in fields):
                continue                    # the cached result of a page-number field
            if tag != "br" and _in_section_number(el):
                continue                    # "2.1" before a heading: written by the build, not part of the heading
            if tag == "delText" or del_stack:
                kind, (author, date) = "del", (del_stack[-1] if del_stack else ("", ""))
            elif ins_stack:
                kind, (author, date) = "ins", ins_stack[-1]
            else:
                kind, (author, date) = "eq", ("", "")
            if para_stack and not skip_note:
                para_stack[-1].add(kind, text, author, date)
            if kind != "del":
                for buf in open_ids.values():
                    buf.append(text)
    return position


def extract_anchors(z: zipfile.ZipFile, nodes: dict[str, CommentNode]) -> DocModel:
    """Walk document.xml (and footnotes.xml / endnotes.xml) to recover, for
    every comment id, the text it was anchored to and the paragraph it
    starts in; also returns every paragraph's text (with tracked-change
    segments) and the order in which footnotes are referenced."""
    model = DocModel()
    position = 0
    for part, story in (("word/document.xml", "body"), ("word/footnotes.xml", "footnote"),
                        ("word/endnotes.xml", "endnote")):
        root = load_xml(z, part)
        if root is not None:
            position = _walk_story(root, story, nodes, model, position)
    # paragraphs that are centered by their style rather than directly
    styles = load_xml(z, "word/styles.xml")
    if styles is not None:
        centered_ids = set()
        for st in styles.iter(qn("w:style")):
            jc = st.find(qn("w:pPr") + "/" + qn("w:jc"))
            if jc is not None and jc.get(qn("w:val")) == "center":
                centered_ids.add(st.get(qn("w:styleId")))
        for para in model.paras:
            if not para.align and para.style in centered_ids:
                para.align = "center"
        # Word saved in another language renames the built-in style IDs ("Bibliography" -> "Bibliografia",
        # "Heading1" -> "Nagwek1"), but styles.xml keeps the canonical English name. Put that name first, so the
        # checks for bibliography / heading / quote / title paragraphs still recognise them.
        names = {}
        for st in styles.iter(qn("w:style")):
            nm = st.find(qn("w:name"))
            if nm is not None and st.get(qn("w:styleId")):
                names[st.get(qn("w:styleId"))] = nm.get(qn("w:val")) or ""
        for para in model.paras:
            nm = names.get(para.style or "")
            if nm and nm.replace(" ", "").lower() != (para.style or "").lower():
                para.style = f"{nm} {para.style}"
    return model


def build_threads(nodes: dict[str, CommentNode]) -> list[CommentNode]:
    roots = []
    by_para_id = {n.para_id: n for n in nodes.values() if n.para_id}
    for n in nodes.values():
        if n.para_id_parent and n.para_id_parent in by_para_id:
            by_para_id[n.para_id_parent].replies.append(n)
        else:
            roots.append(n)
    for r in roots:
        r.replies.sort(key=lambda c: c.date)
    # Document order, not comment date: a reply can be dated well after
    # its root, and dating alone would scatter a thread's placement.
    # Document order also lets placement use a forward-moving cursor
    # below, since Word comments are (almost always) anchored in the
    # order they appear in the text.
    roots.sort(key=lambda c: c.doc_position)
    return roots


def _no_close(s: str) -> str:
    """Text placed inside <!-- ... --> must not contain its own terminator."""
    return s.replace("-->", "--&gt;")


def render_thread(node: CommentNode, depth: int = 0) -> str:
    indent = "  " * depth
    status = " [RESOLVED]" if node.done else ""
    # continuation lines (paragraph/list lines of a multi-line comment) are indented two spaces, as in a
    # hand-written block; review-comments.lua strips them again
    body = "\n".join(("  " + l) if i and l.strip() else l for i, l in enumerate(_no_close(node.text).split("\n")))
    lines = [f"{indent}- **{node.author}** ({node.date}){status}: {body}"]
    for reply in node.replies:
        lines.append(render_thread(reply, depth + 1))
    return "\n".join(lines)


def _occurrence(pre: str, phrase: str) -> int:
    """Which time `phrase` occurs, when it starts right after `pre` (1 = the first), counted as the app counts:
    curly quotes straight, any space a plain space, lower case, overlapping."""
    def norm(t):
        return re.sub(r"\s", " ", re.sub(r"[“”„″]", '"', re.sub(r"[‘’‛′]", "'", t))).lower()
    pre = norm(pre).rstrip() + (" " if pre[-1:].isspace() else "")
    w = norm(phrase)
    if not w:
        return 1
    every, n, k = pre + w, 0, (pre + w).find(w)
    while 0 <= k <= len(pre):
        n += 1
        k = every.find(w, k + 1)
    return max(1, n)


def render_block(node: CommentNode, note_key: str | None = None, approx: bool = False) -> str:
    anchor = node.anchor_text.strip()
    anchor_display = f' anchored to: "{_no_close(anchor[:80])}{"..." if len(anchor) > 80 else ""}"' if anchor else ""
    n = _occurrence(node.pre_text, anchor[:80]) if anchor else 1
    if n > 1:                        # the same words occur earlier in the paragraph: "(2)" says which time it is
        anchor_display += f" ({n})"
    on = f" on [^{note_key}]" if note_key else ""
    # approx: the paragraph this comment was made on no longer exists in the
    # markdown (rewritten or removed since the docx was built), so the block
    # sits after the nearest preceding paragraph that does.
    near = " (approximate position: its paragraph is no longer in the text)" if approx else ""
    return f"<!-- REVIEW{on}{near}{anchor_display}\n{render_thread(node)}\n-->"


# ---------------------------------------------------------------------------
# Text normalisation shared by both sides
# ---------------------------------------------------------------------------

_CHAR_MAP = {
    "’": "'", "‘": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"',
    "—": "-", "–": "-", "−": "-", "‑": "-", "‐": "-",
    "…": "...",
    " ": " ", " ": " ", " ": " ", " ": " ",
    "​": "", "‌": "", "‍": "", "﻿": "", "­": "",
}

# Markdown syntax that never appears as text in the docx. Tried in order at
# every position while normalising markdown.
_MD_TOKEN = re.compile(
    r"""
      (?P<pglink>\[[^\]]*\]\(\#(?:pgs?|pp)-[^)]*\))
    | (?P<html><!--.*?-->)
    | (?P<fence>(?<![^\n]):{3,}[^\n]*(?:\n|$))
    | (?P<fnref>\[\^[^\]\s]+\])
    | (?P<spanclose>\]\{[^}]*\})
    | (?P<attrs>\s*\{[.\#][^}]*\})
    | (?P<spanopen>\[(?=[^\[\]]*\]\{))
    | (?P<hl>==)
    | (?P<dash3>---)
    | (?P<dash2>--)
    | (?P<hardbreak>\\\n)
    | (?P<esc>\\(?=[!-/:-@\[-`{-~]))
    | (?P<emph>[*_])
    """,
    re.X | re.S,
)
_LINE_PREFIX = re.compile(r"(?:#{1,6}[ \t]+|>+[ \t]?)")
_CITE_GROUP = re.compile(r"\[(?=[^\]\[]*@)((?:[^\]\[;]*@[\w:.\-/]+[^\]\[;]*;?\s*)+)\](?!\(|\{)")
_CITE_ITEM = re.compile(r"^[^@]*@([\w:.\-/]+)(.*)$", re.S)


def _render_cite_group(inner: str):
    """'@delorme1981, 12; @moreau1965' -> 'Delorme, 1981, 12; Moreau, 1965' when every key is known, else None."""
    out = []
    for item in inner.split(";"):
        if not item.strip():
            continue
        m = _CITE_ITEM.match(item)
        if not m or m.group(1) not in CITE_REV:
            return None
        loc = m.group(2).strip(" ,")
        out.append(CITE_REV[m.group(1)] + (", " + loc if loc else ""))
    return "; ".join(out) or None


# The marks of an open suggestion ({++added++}, {--deleted--}, {~~old~>new~~}) count as one character each in the
# normalised text, on both sides: keep_own_suggestions() writes them back into the docx, so an untouched suggestion
# compares as equal, and accepting or rejecting it in Word comes back as the removal of its marks.
_CRITIC_TOKEN = re.compile(r"(?P<open>\{\+\+|\{--|\{~~)|(?P<mid>~>)|(?P<close>(?:\+\+|--|~~)\})(?P<sig>\{>>@[^<]*<<\})?")
_CRITIC_CHAR = {"{++": "\ue010", "++}": "\ue011", "{--": "\ue012", "--}": "\ue013", "{~~": "\ue014", "~~}": "\ue015",
                "~>": "\ue016"}


def norm_with_map(text: str, md: bool, skip: int = 0):
    """Normalise `text` for fuzzy comparison and return (norm, starts, ends):
    norm[i] came from text[starts[i]:ends[i]]. With md=True markdown syntax
    that would not appear in the docx (footnote markers, emphasis, span
    attributes, HTML comments, heading/blockquote prefixes) is dropped;
    smart punctuation is folded (curly quotes, en/em dashes, ellipsis) on
    both sides so `---` in the source matches an em dash in the docx."""
    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []

    def emit(s: str, a: int, b: int):
        for ch in s:
            if ch.isspace():
                if out and out[-1] == " ":
                    ends[-1] = b
                    continue
                ch = " "
            out.append(ch)
            starts.append(a)
            ends.append(b)

    i, n = skip, len(text)
    while i < n:
        if md and text.startswith("{>>", i):             # a plain comment {>>why<<}: a Word comment in the docx
            c = text.find("<<}", i)
            if c > 0:
                i = c + 3
                continue
        if text[i] in "{+-~":
            m = _CRITIC_TOKEN.match(text, i)
            if m:
                emit(_CRITIC_CHAR[m.group("open") or m.group("mid") or m.group("close")], i, m.end())
                i = m.end()
                if md and not m.group("close"):          # {++## Heading++}: the # signs aren't in the docx
                    h = re.compile(r"#{1,6}[ \t]+").match(text, i)
                    i = h.end() if h else i
                continue
        if md:
            if (i == 0 or text[i - 1] == "\n"):
                m = _LINE_PREFIX.match(text, i)
                if m:
                    i = m.end()
                    continue
            if CITE_REV and text[i] == "[" and text.startswith("[", i):
                cm = _CITE_GROUP.match(text, i)
                rendered = _render_cite_group(cm.group(1)) if cm else None
                if rendered:
                    emit(rendered, i, cm.end())
                    i = cm.end()
                    continue
            m = _MD_TOKEN.match(text, i)
            if m:
                kind = m.lastgroup
                if kind == "pglink":
                    emit(PG_MARK, i, m.end())
                elif kind == "dash3" or kind == "dash2":
                    emit("-", i, m.end())
                elif kind == "hardbreak":
                    emit(" ", i, m.end())
                i = m.end()
                continue
        ch = text[i]
        emit(_CHAR_MAP.get(ch, ch), i, i + 1)
        i += 1
    return "".join(out), starts, ends


# A block's markdown -> how it reads in the docx (normalised), filled by rendered.py: what an unedited paragraph looks
# like in this project's citation style.
RENDERED: dict = {}


def align_rendered(triple, rendered: str):
    """(norm, starts, ends) of a block's markdown, made to read as `rendered`. Words that read differently (a citation, a
    formula) become one piece: every character of it points at the whole markdown source."""
    norm, starts, ends = triple
    a, b = [[(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S+", s)] for s in (norm, rendered)]
    out, st, en = [], [], []

    def put(text, s, e):
        for ch in text:
            out.append(ch)
            st.append(s)
            en.append(e)

    def same(i, j):                                          # a word the two have in common, character by character
        out.extend(norm[i:j])
        st.extend(starts[i:j])
        en.extend(ends[i:j])

    done = 0                                                 # how far into the markdown (raw) we are
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [t[0] for t in a], [t[0] for t in b], autojunk=False).get_opcodes():
        if j1 == j2:
            continue
        if out and out[-1] != " ":
            put(" ", done, starts[a[i1][1]] if i1 < i2 and starts[a[i1][1]] > done else done)
        if tag == "equal":
            for k in range(i2 - i1):
                if k:
                    same(a[i1 + k - 1][2], a[i1 + k][1])
                same(a[i1 + k][1], a[i1 + k][2])
        elif tag == "insert":
            put(rendered[b[j1][1]:b[j2 - 1][2]], done, done)
            continue
        else:
            i, j, x, y = a[i1][1], a[i2 - 1][2], b[j1][1], b[j2 - 1][2]
            punct = ".,;:!?'\"()"
            while i < j and x < y and norm[i] == rendered[x] and (norm[i] in punct):
                same(i, i + 1)
                i, x = i + 1, x + 1
            tail = 0
            while j - tail > i and y - tail > x and norm[j - tail - 1] == rendered[y - tail - 1] and norm[j - tail - 1] in punct:
                tail += 1
            if y - tail > x:
                s, e = (starts[i], ends[j - tail - 1]) if j - tail > i else ((en[-1] if en else 0),) * 2
                put(rendered[x:y - tail], s, e)
            same(j - tail, j)
        done = ends[a[i2 - 1][2] - 1]
    return "".join(out), st, en


def in_one_piece(starts: list, ends: list, i: int) -> bool:
    """Is offset i of a block's norm inside a piece that reads differently in the markdown (a citation, a formula)?"""
    return 0 < i < len(starts) and starts[i - 1] == starts[i] and ends[i - 1] == ends[i]


def is_quote_style(style) -> bool:
    st = (style or "").lower()
    return ("quot" in st and "after" not in st) or st.startswith("block")       # "AfterQuote" is body text


def norm_plain(text: str) -> str:
    return norm_with_map(unicodedata.normalize("NFC", text), md=False)[0].strip()


def _shingles(norm: str, k: int = 3) -> set:
    words = norm.lower().split()
    if len(words) < k:
        return {tuple(words)} if words else set()
    return {tuple(words[i:i + k]) for i in range(len(words) - k + 1)}


def _dice(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def similarity(a_norm: str, b_norm: str) -> float:
    """Paragraph-level similarity, 0..1. Long text: Dice over word
    3-grams (fast, tolerant of small edits and of a citation rendering
    differently in the docx). Short text (headings, footnotes): plain
    sequence ratio."""
    if len(a_norm.split()) < 8 or len(b_norm.split()) < 8:
        return difflib.SequenceMatcher(None, a_norm.lower(), b_norm.lower(), autojunk=False).ratio()
    return _dice(_shingles(a_norm), _shingles(b_norm))


# ---------------------------------------------------------------------------
# Markdown side: blocks
# ---------------------------------------------------------------------------

_FOOTDEF_RE = re.compile(r"^\[\^([^\]\s]+)\]:[ \t]*")
_BLANK_SPLIT = re.compile(r"(\n[ \t]*\n(?:[ \t]*\n)*)")


@dataclass
class Block:
    kind: str          # "front" | "html" | "def" | "para"
    text: str
    sep: str = ""      # the blank-line run that followed this block in the source
    key: str | None = None   # footnote key, for kind == "def"
    _cache: tuple | None = None

    def norm(self):
        reads = RENDERED.get(self.text)
        if self._cache is None or self._cache[0] != (self.text, len(CITE_REV), reads):
            skip = 0
            if self.kind == "def":
                m = _FOOTDEF_RE.match(self.text)
                skip = m.end() if m else 0
            triple = norm_with_map(self.text, md=True, skip=skip)
            self._cache = ((self.text, len(CITE_REV), reads), align_rendered(triple, reads) if reads else triple)
        return self._cache[1]


def _classify(chunk: str) -> str:
    visible = re.sub(r"<!--.*?-->", "", chunk, flags=re.S).strip()
    if not visible:
        return "html"
    if _FOOTDEF_RE.match(chunk.lstrip()):
        return "def"
    return "para"


def parse_blocks(md_text: str) -> list[Block]:
    """Split markdown into blocks on blank lines -- EXCEPT that a blank
    line inside an open `<!-- ... -->` comment does not end the block --
    keeping the exact separators so the text can be reassembled
    byte-for-byte. YAML frontmatter is its own "front" block (never a
    placement target); each footnote definition is its own "def" block;
    an indented block right after a definition is its continuation."""
    blocks: list[Block] = []
    rest = md_text
    fm = re.match(r"---[ \t]*\n.*?\n(?:---|\.\.\.)[ \t]*\n", rest, re.S)
    if fm:
        lead = re.match(r"\n*", rest[fm.end():]).group(0)
        blocks.append(Block("front", fm.group(0), lead))
        rest = rest[fm.end() + len(lead):]

    parts = _BLANK_SPLIT.split(rest)          # chunk, sep, chunk, sep, ...
    chunks: list[tuple[str, str]] = []
    i = 0
    while i < len(parts):
        chunk = parts[i]
        sep = parts[i + 1] if i + 1 < len(parts) else ""
        # a blank line inside an unclosed HTML comment doesn't end the block
        while chunk.count("<!--") > chunk.count("-->") and i + 2 < len(parts):
            chunk = chunk + sep + parts[i + 2]
            sep = parts[i + 3] if i + 3 < len(parts) else ""
            i += 2
        chunks.append((chunk, sep))
        i += 2

    for chunk, sep in chunks:
        kind = _classify(chunk)
        if kind == "def":
            # one Block per definition; lines between definitions are joined by "\n"
            groups: list[list[str]] = []
            for line in chunk.split("\n"):
                if _FOOTDEF_RE.match(line) or not groups:
                    groups.append([line])
                else:
                    groups[-1].append(line)
            for gi, g in enumerate(groups):
                text = "\n".join(g)
                key = _FOOTDEF_RE.match(g[0]).group(1) if _FOOTDEF_RE.match(g[0]) else None
                blocks.append(Block("def", text, sep if gi == len(groups) - 1 else "\n", key))
        elif kind == "para" and blocks and blocks[-1].kind == "def" and re.match(r"(?: {4}|\t)", chunk):
            prev = blocks[-1]
            prev.text = prev.text + prev.sep + chunk      # continuation paragraph of a footnote
            prev.sep = sep
        else:
            blocks.append(Block(kind, chunk, sep))
    return blocks


def join_blocks(blocks: list[Block]) -> str:
    return "".join(b.text + b.sep for b in blocks)


def unit_end(blocks: list[Block], i: int) -> int:
    """Index of the last block belonging to paragraph i: the run of
    footnote definitions right beneath it (and any earlier REVIEW blocks
    interleaved with them). A comment is inserted after this, so a
    paragraph and its notes stay together."""
    last = i
    j = i + 1
    while j < len(blocks):
        b = blocks[j]
        if b.kind == "def":
            last = j
        elif b.kind == "html" and b.text.lstrip().startswith("<!-- REVIEW"):
            pass
        else:
            break
        j += 1
    return last


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

def best_para_block(target_norm: str, blocks: list[Block], cursor: int = 0) -> tuple[int | None, float]:
    """Best-matching 'para' block for a docx paragraph's normalised text.
    Near-ties go to the nearest block at or after `cursor` (comments are
    made in reading order)."""
    if not target_norm.strip():
        return None, 0.0
    scores: dict[int, float] = {}
    for i, b in enumerate(blocks):
        if b.kind != "para":
            continue
        scores[i] = similarity(target_norm, b.norm()[0].strip())
    if not scores:
        return None, 0.0
    best = max(scores.values())
    # short text (headings, one-liners) is compared by plain sequence ratio,
    # which needs a stricter bar than the 3-gram Dice used for paragraphs
    threshold = 0.75 if len(target_norm.split()) < 8 else PARA_MATCH_THRESHOLD
    if best < threshold:
        return None, best
    cands = [i for i, s in scores.items() if s >= best - 0.02]
    forward = [i for i in cands if i >= cursor]
    return (min(forward) if forward else min(cands, key=lambda i: cursor - i)), best


def build_note_map(model: DocModel, blocks: list[Block]) -> dict[str, str]:
    """docx footnote id -> markdown footnote key. Primary method: the nth
    footnote referenced in the docx body is the nth `[^key]` referenced in
    the markdown body (robust to text edits inside the note). Verified
    against note text; falls back to text matching when the counts differ
    (a note was added/removed) or the order check fails."""
    defs = {b.key: b for b in blocks if b.kind == "def" and b.key}
    order: list[str] = []
    for b in blocks:
        if b.kind == "para":
            for m in re.finditer(r"\[\^([^\]\s]+)\]", b.text):
                k = m.group(1)
                if k in defs and k not in order:
                    order.append(k)

    def note_sim(nid: str, key: str) -> float:
        # the note as it reads now AND as it read before the tracked edits: a note deleted outright (or with a long
        # comment typed into it) only resembles its markdown definition in one of the two
        b = defs[key].norm()[0].strip().lower()
        best = 0.0
        for txt in (model.note_new(nid), " ".join(q.old for q in model.note_paras(nid)).strip()):
            a = norm_plain(txt).lower()
            if a:
                best = max(best, difflib.SequenceMatcher(None, a, b, autojunk=False).ratio())
        return best

    ids = [i for i in model.note_order if i not in model.note_inserted]   # footnotes added with Track Changes have no markdown counterpart yet
    if ids and len(ids) == len(order):
        pos = dict(zip(ids, order))
        good = sum(1 for n, k in pos.items() if note_sim(n, k) >= 0.5)
        if good / len(pos) >= 0.5:
            return pos

    mapping: dict[str, str] = {}
    used: set[str] = set()
    for nid in ids:
        scored = sorted(((note_sim(nid, k), k) for k in defs if k not in used), reverse=True)
        if scored and scored[0][0] >= 0.5:
            mapping[nid] = scored[0][1]
            used.add(scored[0][1])
    # notes whose text was rewritten or deleted outright match nothing by text: pair them by position between their
    # mapped neighbours (the notes sit in the same order in both texts), where the gaps hold equally many on each side
    pos_md = {k: j for j, k in enumerate(order)}
    anchors, last_j = [], -1
    for i, nid in enumerate(ids):
        j = pos_md.get(mapping.get(nid, ""), None)
        if j is not None and j > last_j:
            anchors.append((i, j))
            last_j = j
    anchors = [(-1, -1)] + anchors + [(len(ids), len(order))]
    for (i1, j1), (i2, j2) in zip(anchors, anchors[1:]):
        gap_ids = [n for n in ids[i1 + 1:i2] if n not in mapping]
        gap_keys = [k for k in order[j1 + 1:j2] if k not in used]
        if gap_ids and len(gap_ids) == len(gap_keys):
            for n, k in zip(gap_ids, gap_keys):
                mapping[n] = k
                used.add(k)
    return mapping


def find_best_paragraph(anchor_text: str, paragraphs: list[str], cursor: int = 0) -> int | None:
    """Fallback: place a comment by its anchored PHRASE alone (used only
    when the docx paragraph itself can't be matched). `paragraphs` are
    already-normalised markdown paragraph texts ('' for non-paragraphs).
    An exact substring match is required for short anchors; anchors of
    30+ characters may also match on a single long, near-verbatim
    stretch (never on scattered characters: a ~20-character anchor
    scored against a 1,500-character paragraph 'covers' most of its
    characters by chance alone, which used to misplace comments)."""
    anchor = norm_plain(anchor_text).lower()
    if len(anchor) < 6:
        return None
    paras = [p.lower() for p in paragraphs]
    candidates = [i for i, p in enumerate(paras) if anchor in p]
    if not candidates and len(anchor) >= 30:
        best_len, best_idx = 0, []
        for i, p in enumerate(paras):
            if not p:
                continue
            m = difflib.SequenceMatcher(None, anchor, p, autojunk=False).find_longest_match(0, len(anchor), 0, len(p))
            if m.size > best_len:
                best_len, best_idx = m.size, [i]
            elif m.size == best_len and m.size:
                best_idx.append(i)
        if best_len >= 0.8 * len(anchor):
            candidates = best_idx
    if not candidates:
        return None
    forward = [i for i in candidates if i >= cursor]
    return min(forward) if forward else min(candidates, key=lambda i: cursor - i)


# Matches an .editorial or .to-author span's attribute block, e.g.
# {.to-author author="Mara Ellison" date="2026-09-21T17:10:00Z"
# note="..."} -- used to recognize a Word comment that's just this
# script's own round trip of an already-existing editorial span coming
# back around, rather than something genuinely new from the reviewer.
_EDITORIAL_SPAN_RE = re.compile(r"\{\.(?:editorial|to-author)\s+([^}]*)\}")
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')


def existing_comment_keys(md_text: str) -> set[tuple[str, str, str]]:
    """(author, date, note) for every .editorial/.to-author span already
    in md_text -- a chapter's own comments.lua/link_citations.py-authored
    spans become real Word comments in the built docx (see comments.lua),
    so a comment coming back from that same round trip has identical
    author/date/note text to the span it started as. Matching all three
    (not just the note text) avoids a false-positive dedup if two
    unrelated comments happen to say the same short thing."""
    keys = set()
    for m in _EDITORIAL_SPAN_RE.finditer(md_text):
        attrs = dict(_ATTR_RE.findall(m.group(1)))
        keys.add((attrs.get("author", ""), attrs.get("date", ""), attrs.get("note", "")))
    return keys


_REVIEW_BLOCK_RE = re.compile(r"<!--\s*REVIEW(?:-AUTHOR)?\b.*?-->", re.DOTALL)
_REVIEW_MSG_RE = re.compile(r"^\s*- \*\*(.*?)\*\*\s*\(([^)]*)\)(?:\s*\[RESOLVED\])?\s*:\s*(.*)$")


def _norm_msg(text: str) -> str:
    """Comparison form of a comment's text: what survives the md -> docx ->
    md trip (markdown emphasis becomes formatting, pandoc's smart typography
    curls quotes and turns -- into an en dash, review-comments.lua prefixes a
    reply with "Reply:")."""
    t = re.sub(r"^\s*Reply:\s*", "", text.strip())
    t = re.sub(r"^\[approximate position:[^\]]*\]\s*", "", t)
    t = re.sub(r"(?m)^[ \t]*(?:[*+\u2022\u25e6\u2013-]|\d+\.)[ \t]+", "", t)     # list markers (md or docx glyphs)
    t = re.sub(r"[*_`]", "", t)
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'),
                 ("---", "\u2013"), ("--", "\u2013"), ("\u2014", "\u2013"), ("\u00a0", " "), ("\u2026", "...")):
        t = t.replace(a, b)
    # all whitespace goes: a line break inside a comment survives as nothing
    # in the docx text, so "passage:\nDamascius" and "passage:Damascius" must match
    return re.sub(r"\s+", "", t).lower()[:160]


def existing_review_keys(md_text: str) -> set[tuple[str, str, str]]:
    """(author, date-to-the-minute, normalised text) for every message in the
    `<!-- REVIEW -->` blocks already in md_text. review-comments.lua turns
    those into real Word comments in the internal docx, so when that docx
    comes back the same comments arrive again; matching them here keeps
    them from being inserted a second time."""
    keys = set()
    for block in _REVIEW_BLOCK_RE.finditer(md_text):
        cur = None
        for line in block.group(0).splitlines()[1:]:
            m = _REVIEW_MSG_RE.match(line)
            if m:
                if cur:
                    keys.add((cur[0], cur[1], _norm_msg(cur[2])))
                cur = [m.group(1).strip(), m.group(2)[:16], m.group(3)]
            elif cur and not line.strip().startswith("-->"):
                cur[2] += " " + line.strip()
        if cur:
            keys.add((cur[0], cur[1], _norm_msg(cur[2].replace("-->", ""))))
    return keys


# ---------------------------------------------------------------------------
# Tracked changes
# ---------------------------------------------------------------------------

@dataclass
class Hunk:
    old_start: int       # offsets into DocPara.old
    old_end: int
    deleted: str
    inserted: str
    author: str
    date: str
    ins_refs: list = field(default_factory=list)   # docx footnote ids of the references inside `inserted`, in order
    del_refs: list = field(default_factory=list)   # ... and of the references inside `deleted`


def para_hunks(para: DocPara) -> list[Hunk]:
    hunks: list[Hunk] = []
    pos = 0
    cur: Hunk | None = None
    ref_i = 0
    for kind, text, author, date in para.segments:
        n_refs = text.count(FN_MARK)
        seg_refs = para.refs[ref_i:ref_i + n_refs]
        ref_i += n_refs
        if kind == "eq":
            if cur:
                hunks.append(cur)
                cur = None
            pos += len(text)
            continue
        if cur is None:
            cur = Hunk(pos, pos, "", "", author, date)
        if kind == "del":
            cur.deleted += text
            cur.del_refs += seg_refs
            pos += len(text)
            cur.old_end = pos
        else:
            cur.inserted += text
            cur.ins_refs += seg_refs
    if cur:
        hunks.append(cur)
    return hunks


# Rendered short citations ("Delorme, 1981") -> citation keys, so text typed into a footnote or paragraph in Word
# comes back as [@delorme1981] and not as plain text. Filled by set_cite_map() before anything is inserted.
CITE_MAP: list = []                      # [(rendered string, key)], longest string first
CITE_REV: dict = {}                      # key -> rendered string ("Delorme, 1981"); lets the markdown be compared with the docx
_CK_OPEN, _CK_CLOSE = "\ue001", "\ue002"


def _surnames(who: str) -> list:
    # a name in braces of its own ({Clement of Alexandria}, {Springer and Co}) is one name, printed as it stands
    whole: list[str] = []

    def hold(m) -> str:
        whole.append(re.sub(r"[{}\\]", "", m.group(2)).strip())
        return f"{m.group(1)}\x00{len(whole) - 1}\x00"
    who = re.sub(r"(^|\sand\s+)\{+((?:[^{}]|\{[^{}]*\})*)\}+(?=\s+and\s|\s*$)", hold, (who or "").strip())
    who = re.sub(r"[{}\\]", "", who)
    out = []
    for a in re.split(r"\s+and\s+", who):
        a = a.strip()
        if re.fullmatch(r"\x00\d+\x00", a):
            out.append(whole[int(a.strip("\x00"))])
            continue
        if not a:
            continue
        if re.search(r"\bfamily\s*=", a):                # biblatex key=value name: "family=Berg, given=R.M., prefix=van den, useprefix=true"
            kv = {m.group(1).lower(): m.group(2).strip() for m in re.finditer(r"(\w+)\s*=\s*([^,]*)", a)}
            pre = kv.get("prefix", "") if kv.get("useprefix", "").lower() == "true" else ""
            out.append((pre + " " + kv.get("family", "")).strip())
            continue
        out.append(a.split(",")[0].strip() if "," in a else (a.split()[-1] if a.split() else a))
    return out


def set_cite_map(entries: list) -> int:
    """entries: [{"key", "author", "year"}] (volume.bib plus the draft entries). The string a short citation takes in a
    note is "Surname, year" / "A and B, year" / "A et al., year"; a key ending in a letter after the year ("delorme1995b")
    gives "Delorme, 1995b". Ambiguous strings keep the first key in alphabetical order."""
    strings: dict = {}
    for e in entries:
        names = _surnames(e.get("author", ""))
        if not names:
            continue
        who = names[0] if len(names) == 1 else (" and ".join(names) if len(names) == 2 else names[0] + " et al.")
        ym = re.match(r"\s*(\d{4})(?:\s*(?:/|\u2013|--?)\s*(\d{4}))?", e.get("year") or "")
        if not ym:
            continue
        year = ym.group(1) + ("\u2013" + ym.group(2) if ym.group(2) and ym.group(2) != ym.group(1) else "")   # a date range prints as 1993-2022
        m = re.search(r"(1[0-9]|20)\d\d([a-z])$", e["key"])
        if m:
            year += m.group(2)
        strings.setdefault(f"{who}, {year}", []).append(e["key"])
    CITE_MAP[:] = sorted(((st, sorted(ks)[0]) for st, ks in strings.items()), key=lambda x: -len(x[0]))
    CITE_REV.clear()
    CITE_REV.update({k: st for st, ks in strings.items() for k in ks})
    return len(CITE_MAP)


def cites_to_keys(text: str) -> str:
    """Replace rendered short citations by placeholders (turned into [@key] by to_md after escaping)."""
    for st, k in CITE_MAP:
        text = re.sub(r"(?<![\w\-])" + re.escape(st) + r"(?![\w])", f"{_CK_OPEN}{k}{_CK_CLOSE}", text)
    return text


def cites_to_keys_md(md: str) -> str:
    """Short citations in text that is ALREADY markdown (pandoc's rendering of the docx) -> [@key]."""
    if not CITE_MAP:
        return md
    return re.sub(_CK_OPEN + r"([^" + _CK_CLOSE + r"]*)" + _CK_CLOSE, lambda m: "[@" + m.group(1) + "]", cites_to_keys(md))


def to_md(text: str) -> str:
    """Inserted docx text -> markdown source. Reverses smart punctuation
    (the pipeline builds with +smart, so straight quotes and `--`/`---`
    come back out as curly quotes and dashes) and escapes characters
    that would otherwise start markdown syntax. Rendered short citations
    ("Delorme, 1981") become [@delorme1981] when the bibliography is known."""
    if CITE_MAP:
        text = cites_to_keys(text)
    return _to_md(text)


def _to_md(text: str) -> str:
    text = text.replace("—", "---").replace("–", "--").replace("…", "...")
    for a, b in (("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'),
                 (" ", " "), (" ", " ")):
        text = text.replace(a, b)
    text = re.sub(r"([\\*_`<])", r"\\\1", text)
    text = re.sub(r"(?<![\w.])@(?=\w)", r"\\@", text)
    text = re.sub(_CK_OPEN + r"([^" + _CK_CLOSE + r"]*)" + _CK_CLOSE, lambda m: "[@" + m.group(1).replace("\\", "") + "]", text)
    return text


def _ctx(norm: str, a: int, b: int, width: int = 40) -> str:
    return f"...{norm[max(0, a - width):a]}[{norm[a:b]}]{norm[b:b + width]}..."


@dataclass
class ChangeReport:
    where: str
    deleted: str
    inserted: str
    author: str
    date: str
    applied: bool
    reason: str = ""


def _fuzzy_span(m_norm: str, del_norm: str, near: int | None):
    """(start, end) in m_norm of the text that is, with a typo or two, `del_norm`: found by its first and last words
    (the stretch between must be about as long and >= 70% similar). None when there is no such stretch."""
    head, tail = del_norm[:12], del_norm[-10:]
    best = None
    pos = m_norm.find(head)
    while pos != -1:
        lo = pos + len(head)
        t = m_norm.find(tail, lo - 2, pos + len(del_norm) + 25)
        if t != -1:
            end = t + len(tail)
            if difflib.SequenceMatcher(None, m_norm[pos:end].lower(), del_norm.lower(), autojunk=False).ratio() >= 0.7:
                d = abs(pos - near) if near is not None else 0
                if best is None or d < best[0]:
                    best = (d, pos, end)
        pos = m_norm.find(head, pos + 1)
    return (best[1], best[2]) if best else None


def apply_hunks_to_block(block: Block, para: DocPara, where: str, note_keys: dict | None = None,
                         used_notes: set | None = None, dead_notes: dict | None = None,
                         removed_keys: set | None = None) -> tuple[list[ChangeReport], list[str]]:
    """Locate and apply each tracked-change hunk of `para` inside `block`.
    Returns (reports, change_blocks) -- change_blocks are the
    `<!-- CHANGE -->` notes for hunks that could not be applied safely.

    `note_keys` maps the docx ids of footnotes ADDED with Track Changes to fresh markdown keys; `dead_notes` maps the
    docx ids of existing footnotes to their markdown keys, so a deletion that takes a footnote reference with it can
    remove that reference -- the keys of the notes that lost their last reference go into `removed_keys`, and the
    caller drops their definitions."""
    hunks = para_hunks(para)
    reports: list[ChangeReport] = []
    leftovers: list[str] = []
    if not hunks:
        return reports, leftovers

    old_raw = unicodedata.normalize("NFC", para.old)
    o_norm, o_starts, _ = norm_with_map(old_raw, md=False)
    m_norm, m_starts, m_ends = block.norm()
    ops = difflib.SequenceMatcher(None, m_norm, o_norm, autojunk=False).get_opcodes()

    def to_md_idx(o_idx: int) -> int | None:
        for tag, i1, i2, j1, j2 in ops:
            if j1 <= o_idx <= j2:
                if tag == "equal":
                    return i1 + (o_idx - j1)
                if o_idx == j1:
                    return i1
                if o_idx == j2:
                    return i2
                return None
        return None

    edits: list[tuple[int, int, str, Hunk]] = []
    raw = block.text
    reads = raw in RENDERED
    read_edits: list[tuple[int, int, str]] = []
    for h in hunks:
        # docx raw offsets -> normalised offsets -> markdown normalised offsets
        na = bisect.bisect_left(o_starts, h.old_start)
        nb = bisect.bisect_left(o_starts, h.old_end)
        ma, mb = to_md_idx(na), to_md_idx(nb)
        del_norm = norm_plain(h.deleted.replace(FN_MARK, ""))
        if (len(del_norm) >= 25 and FN_MARK not in h.deleted and not h.inserted.strip()
                and difflib.SequenceMatcher(None, m_norm, del_norm, autojunk=False).find_longest_match(
                    0, len(m_norm), 0, len(del_norm)).size < 0.5 * len(del_norm)):
            # a deletion of text the markdown no longer has (it was removed here after the docx was sent): nothing to do
            reports.append(ChangeReport(where, h.deleted, h.inserted, h.author, h.date, True,
                                        "the markdown no longer has this text"))
            continue
        if (h.deleted.strip().isdigit() and h.inserted.strip().isdigit() and "](#fn-" in block.text):
            # a note number typed over in a cross-reference ("cf. n. 85"): the markdown links to the note and the number
            # is regenerated from the note's position, so there is nothing to change
            reports.append(ChangeReport(where, h.deleted, h.inserted, h.author, h.date, True,
                                        "a note number in a cross-reference is generated from the link"))
            continue
        trimmed = False
        if not del_norm and FN_MARK in h.deleted and ma is not None:
            mb = ma           # only footnote reference(s) deleted: the place is one point, the references get taken in below
        # an edit at the very END of the paragraph is anchored to the end of the markdown text: the middle of a note
        # (e.g. a rendered citation, "Kessler, 2020" for `[@kessler2020]`) can't be aligned character by character
        o_len, m_len = len(o_norm.rstrip()), len(m_norm.rstrip())
        if nb >= o_len and na <= nb and m_len and m_norm[:m_len].endswith(del_norm):
            fits = (ma is not None and mb is not None and mb >= ma and (not h.deleted or difflib.SequenceMatcher(
                None, m_norm[ma:mb].strip().lower(), del_norm.lower(), autojunk=False).ratio() >= 0.85))
            if not fits:
                ma, mb = m_len - len(del_norm), m_len
        elif nb >= o_len and na <= nb and del_norm and m_len:
            # the deleted words end the paragraph but the markdown has only the tail of them ("concertn." was typed and
            # corrected in the docx; the markdown never had the typo): delete the part of the tail it does have
            k = 0
            while k < min(m_len, len(del_norm)) and m_norm[m_len - 1 - k] == del_norm[-1 - k]:
                k += 1
            if k >= 1 and m_norm[m_len - k:m_len] == del_norm[len(del_norm) - k:]:
                ma, mb, trimmed = m_len - k, m_len, True
        why = ""
        ins_md = None
        gone_keys: list[str] = []
        if FN_MARK in h.deleted:
            # the deletion takes footnote references with it: fine when every one can be named, so the [^key] markers
            # (and then the notes themselves) can go too
            if not dead_notes or len(h.del_refs) != h.deleted.count(FN_MARK):
                why = "the edit removes a footnote reference"
            else:
                # a note the markdown doesn't have (it was removed there after the docx was sent) needs no removing
                gone_keys = [k for k in (dead_notes.get(r) for r in h.del_refs) if k]
        if why:
            pass
        elif FN_MARK in h.inserted:
            # a footnote added with Track Changes: its reference goes in as [^key] (the note itself is added by the caller)
            if (note_keys and len(h.ins_refs) == h.inserted.count(FN_MARK)
                    and all(r in note_keys for r in h.ins_refs)):
                parts = h.inserted.split(FN_MARK)
                ins_md = "".join(to_md(s) + (f"[^{note_keys[h.ins_refs[i]]}]" if i < len(h.ins_refs) else "")
                                 for i, s in enumerate(parts))
            else:
                why = "the edit adds a footnote reference that isn't a whole new footnote"
        elif (ma is None or mb is None or mb < ma or (h.deleted and not trimmed and difflib.SequenceMatcher(
                None, m_norm[ma:mb].strip().lower(), del_norm.lower(), autojunk=False).ratio() < 0.85)):
            span = _fuzzy_span(m_norm, del_norm, ma) if (h.deleted and len(del_norm) >= 20) else None
            if span is not None:
                ma, mb = span          # the markdown words it slightly differently (a typo in either text)
            elif ma is None or mb is None or mb < ma:
                why = "the paragraph has drifted from the docx around this edit"
            else:
                k = 0               # the markdown has only the end of what was deleted (a stray word typed in the docx)
                while k < min(mb, len(del_norm)) and m_norm[mb - 1 - k] == del_norm[-1 - k]:
                    k += 1
                if k >= 1 and len(del_norm) - k <= 12:
                    ma, trimmed = mb - k, True
                else:
                    why = "the text to delete isn't what the markdown has at that spot"
        if not why and mb >= ma and (in_one_piece(m_starts, m_ends, ma) or in_one_piece(m_starts, m_ends, mb)):
            why = "the edit is inside a citation or something else that the markdown writes differently"
        if not why:
            if h.deleted and (mb > ma or gone_keys):
                if mb > ma:
                    rs, re_ = m_starts[ma], m_ends[mb - 1]
                else:      # only a footnote reference was deleted: it sits right after the previous word
                    rs = re_ = (m_ends[ma - 1] if ma > 0 else 0)
                if gone_keys:
                    # take in the references that sit right after (or before) the deleted words
                    while True:
                        m_ = re.match(r"\[\^([^\]\s]+)\]", raw[re_:])
                        if m_ and m_.group(1) in gone_keys:
                            re_ += m_.end()
                        else:
                            break
                inside = raw[rs:re_]
                inside_refs = re.findall(r"\[\^([^\]\s]+)\]", inside)
                stripped = re.sub(r"\[\^[^\]\s]+\]", "", inside)
                if "]{" in stripped or "{." in stripped or any(k not in gone_keys for k in inside_refs):
                    why = "the edit spans a footnote reference or an editorial comment span"
                elif gone_keys and set(gone_keys) - set(inside_refs):
                    why = "the markdown no longer has the footnote reference this edit deletes"
            elif h.deleted:
                why = "the paragraph has drifted from the docx around this edit"
            else:
                rs = re_ = (m_ends[ma - 1] if ma > 0 else (m_starts[0] if m_starts else 0))
                new_md = ins_md if ins_md is not None else to_md(h.inserted)
                # don't insert inside a closing emphasis marker
                while re_ < len(raw) and raw[re_] in "*_" and new_md[:1] in (" ", ",", ".", ";", ":", "!", "?", ")"):
                    re_ += 1
                rs = re_
        if why:
            reports.append(ChangeReport(where, h.deleted, h.inserted, h.author, h.date, False, why))
            leftovers.append(
                f'<!-- CHANGE not applied ({_no_close(why)}) -- {h.author} {h.date} in {where}: '
                f'delete "{_no_close(h.deleted)}" insert "{_no_close(h.inserted)}" '
                f'near {_no_close(_ctx(o_norm, na, nb))} -->')
            continue
        new_md = ins_md if ins_md is not None else to_md(h.inserted)
        if used_notes is not None:
            used_notes.update(h.ins_refs if ins_md is not None else ())
        if h.deleted and not new_md and rs > 0 and re_ < len(raw) and raw[rs - 1] == " " and raw[re_] == " ":
            re_ += 1      # deleting a word between two spaces: don't leave a double space
        if removed_keys is not None:
            removed_keys.update(k for k in gone_keys if k)
        edits.append((rs, re_, new_md, h))
        read_edits.append((ma, mb, norm_with_map(h.inserted.replace(FN_MARK, ""), md=False)[0]))
        reports.append(ChangeReport(where, h.deleted, h.inserted, h.author, h.date, True))

    for rs, re_, new_md, _ in sorted(edits, key=lambda e: e[0], reverse=True):
        raw = raw[:rs] + new_md + raw[re_:]
    block.text = raw
    if reads and edits:                    # the paragraph as edited reads as it did, with the same edits
        for a_, b_, new in sorted(read_edits, reverse=True):
            m_norm = m_norm[:a_] + new + m_norm[b_:]
        RENDERED[raw] = re.sub(r"\s+", " ", m_norm).strip()
    return reports, leftovers


_FRONT_SPECIALS = re.compile(r'[*_`<\\"]')


def apply_hunks_to_front_scalar(front: Block, key: str, para: DocPara, where: str):
    """Apply a docx paragraph's tracked changes to a one-line quoted YAML value in the front matter (the abstract). The
    value is unquoted, edited like a paragraph, and quoted again. -> (reports, leftovers) or None when the value isn't
    a one-line quoted scalar (the changes are then left as notes by the caller)."""
    m = re.search(r"(?m)^(" + re.escape(key) + r":[ \t]*)(\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\n]|'')*')[ \t]*$", front.text)
    if not m:
        return None
    raw = m.group(2)
    if raw[0] == '"':
        val = re.sub(r"\\(.)", lambda x: {"n": "\n"}.get(x.group(1), x.group(1)), raw[1:-1])
    else:
        val = raw[1:-1].replace("''", "'")
    # text inserted by the docx must come through unchanged: markdown escapes (\*, \_) have no meaning in the abstract
    if any(_FRONT_SPECIALS.search(h.inserted.replace("'", "")) for h in para_hunks(para)):
        return None
    tmp = Block("para", val, "")
    reports, leftovers = apply_hunks_to_block(tmp, para, where)
    new = tmp.text
    if raw[0] == '"':
        new = new.replace("\\", "\\\\").replace('"', '\\"')
        new = '"' + new + '"'
    else:
        new = "'" + new.replace("'", "''") + "'"
    front.text = front.text[:m.start(2)] + new + front.text[m.end(2):]
    return reports, leftovers


# ---------------------------------------------------------------------------
# The merge
# ---------------------------------------------------------------------------

@dataclass
class MergeResult:
    text: str
    placed: int = 0
    unplaced: int = 0
    skipped: int = 0
    resolved_synced: int = 0                          # existing blocks newly marked [RESOLVED]
    resolved_dropped: int = 0                         # resolved threads no longer in the chapter -- not re-added
    generated_dropped: int = 0                        # pipeline notes (link-citations) coming back -- not re-added
    untracked: object = None                          # untracked_edits.UntrackedResult, when requested
    changes: list = field(default_factory=list)      # ChangeReport
    warnings: list = field(default_factory=list)


GENERATED_COMMENT_AUTHORS = {"link-citations"}


def merge_docx_into_text(docx_path: Path, md_text: str, existing_text: str | None = None,
                         apply_changes: bool = False, untracked: str | None = None,
                         stem: str = "chapter", keep_resolved: bool = False, sent="auto") -> MergeResult:
    """
    Core of the extraction: read every comment thread (and, if
    apply_changes, every tracked change) out of docx_path and merge them
    into md_text. Comment threads become <!-- REVIEW --> blocks placed
    after the matching paragraph's footnote block (or under the matching
    footnote definition); tracked changes are applied to the matching
    paragraph/footnote text in place.

    A root comment whose (author, date, text) exactly matches an
    .editorial/.to-author span already present in `existing_text` is
    skipped -- it's this script's own round trip of that span
    (comments.lua turns such a span into a real Word comment on every
    docx build) coming back unchanged, not a new comment from the
    reviewer, and re-inserting it would just duplicate text already
    visible right there in the source. A thread with replies is always
    kept even if its root matches, since the replies themselves are new
    and dropping the whole thread would lose them.

    `existing_text` defaults to `md_text` itself (the ordinary case: the
    text being inserted into is the same chapter file that may already
    carry .editorial/.to-author spans). import_review.py passes them
    separately, because there `md_text` is a FRESH conversion straight
    from the docx -- and a fresh docx->markdown conversion never has
    pandoc-markdown span syntax in it at all, so scanning it for spans
    would always find zero and dedup would silently never fire.
    """
    if existing_text is None:
        existing_text = md_text
    with zipfile.ZipFile(docx_path) as z:
        nodes = parse_comments(z)
        model = extract_anchors(z, nodes)
    threads = build_threads(nodes)

    existing_keys = existing_comment_keys(existing_text)
    review_keys = existing_review_keys(existing_text)

    def _known(n) -> bool:
        return ((n.author, n.date, n.text) in existing_keys
                or (n.author, (n.date or "")[:16], _norm_msg(n.text)) in review_keys)

    skipped = 0
    resolved_dropped = 0
    generated_dropped = 0
    kept = []
    newly_resolved = []
    for node in threads:
        # notes the pipeline itself writes into the chapter (link-citations
        # rebuilds its own on every run) -- a returned copy of one is never news
        # -- nor is a plain {>>comment<<} of the chapter (criticmarkup.lua signs it "Comment"), unless it was answered
        if node.author in GENERATED_COMMENT_AUTHORS or (node.author == "Comment" and not node.replies):
            generated_dropped += 1
            continue
        # a comment (and every reply on it) that is already in the chapter,
        # either as an .editorial/.to-author span or as a REVIEW-block message
        if _known(node) and all(_known(r) for r in node.replies):
            skipped += 1
            # ...but if it has since been resolved in Word, carry that over
            newly_resolved += [x for x in [node] + list(node.replies) if x.done]
            continue
        # a thread resolved in Word that is NOT in the chapter: it was dealt with
        # and its REVIEW block deleted after an earlier round; the returned docx
        # just still carries it. Re-adding it would undo that cleanup.
        if not keep_resolved and node.done and all(r.done for r in node.replies):
            resolved_dropped += 1
            continue
        kept.append(node)
    threads = kept

    blocks = parse_blocks(md_text)
    result = MergeResult(text="", skipped=skipped, resolved_dropped=resolved_dropped,
                         generated_dropped=generated_dropped)
    note_map = build_note_map(model, blocks)
    key_to_idx = {b.key: i for i, b in enumerate(blocks) if b.kind == "def" and b.key}
    # footnotes added with Track Changes: a fresh key each (the note is written under its paragraph when applied)
    new_note_keys: dict[str, str] = {}
    if apply_changes:
        taken_keys = {b.key for b in blocks if b.kind == "def" and b.key}
        n_new = 0
        for nid in model.note_order:
            if nid in model.note_inserted and model.note_new(nid):
                n_new += 1
                while f"ins{n_new}" in taken_keys:
                    n_new += 1
                new_note_keys[nid] = f"ins{n_new}"
                taken_keys.add(f"ins{n_new}")
    used_new_notes: set = set()
    handled_notes: set = set()
    joins: list[tuple[int, int, DocPara]] = []     # (block index, block index it absorbs, docx paragraph)

    insertions: dict[int, list[str]] = {}
    unplaced_blocks: list[str] = []
    joinnotes: list = []        # joins that could not be matched: (note, block idx, docx paragraph, the next one, report)
    nomatch: list = []          # tracked changes whose paragraph isn't in the markdown: (note, inserted text, report)

    body_paras = [p for p in model.paras if p.story == "body"]
    _matched: dict[int, int | None] = {}

    def nearest_preceding_match(para: DocPara) -> int | None:
        """Markdown block index of the closest docx paragraph BEFORE `para`
        that can be matched to a markdown paragraph (computed once, in
        reading order)."""
        if not _matched:
            cur = 0
            for p in body_paras:
                n = norm_plain(p.new)
                idx = None
                if len(n.split()) >= 8:
                    idx, _ = best_para_block(n, blocks, cur)
                    if idx is not None:
                        cur = idx
                _matched[id(p)] = idx
        try:
            pos = next(i for i, p in enumerate(body_paras) if p is para)
        except StopIteration:
            return None
        for p in reversed(body_paras[:pos]):
            if _matched.get(id(p)) is not None:
                return _matched[id(p)]
        return None

    # ---- short citations typed into the docx -> [@keys] ------------------------
    CITE_MAP.clear()
    CITE_REV.clear()
    if apply_changes or untracked:
        try:
            import untracked_edits
            untracked_edits.build_cite_map(docx_path, model, md_text, stem, apply_changes)
        except Exception as exc:
            result.warnings.append(f"short citations were not converted to [@keys] ({exc})")

    # ---- tracked changes -------------------------------------------------
    if apply_changes:
        cursor = 0
        # a note of several paragraphs is one block in the markdown, and edits in its later paragraphs can't be placed
        # paragraph by paragraph: with the untracked-edit pass on, that pass compares the note as a whole; without it,
        # such a note's changes are left as a note
        note_len: dict = {}
        for q in model.paras:
            if q.story == "footnote":
                note_len[q.note_id] = note_len.get(q.note_id, 0) + 1
        loop_paras = []
        for q in model.paras:
            if q.story == "footnote" and note_len.get(q.note_id, 1) > 1 and q.has_changes:
                if untracked:
                    continue
                for h in para_hunks(q):
                    result.changes.append(ChangeReport(f"footnote {q.note_id}", h.deleted, h.inserted, h.author, h.date,
                                                       False, "a note of several paragraphs"))
                    unplaced_blocks.append(
                        f'<!-- CHANGE not applied (note of several paragraphs) -- {h.author} {h.date} in footnote '
                        f'{q.note_id}: delete "{_no_close(h.deleted)}" insert "{_no_close(h.inserted)}" -->')
                continue
            loop_paras.append(q)
        for para in loop_paras:
            if not para.has_changes:
                continue
            if para.story == "footnote" and para.note_id in handled_notes:
                continue                     # a note added with Track Changes: its text was written out whole already
            if para.story == "body":
                idx, score = best_para_block(norm_plain(para.old), blocks, cursor)
                where = "the body text"
                if idx is not None:
                    cursor = idx
            else:
                key = note_map.get(para.note_id) if para.story == "footnote" else None
                idx = key_to_idx.get(key) if key else None
                where = f"[^{key}]" if key else f"footnote {para.note_id}"
                score = 1.0 if idx is not None else 0.0
            if idx is None and para.story == "body" and (para.style or "").strip().lower() == "abstract" \
                    and blocks and blocks[0].kind == "front":
                res_ = apply_hunks_to_front_scalar(blocks[0], "abstract", para, "the abstract")
                if res_ is not None:
                    result.changes.extend(res_[0])
                    if res_[1]:
                        insertions.setdefault(0, []).extend(res_[1])
                    continue
            if idx is None and "bibliograph" in (para.style or "").lower() and para.story == "body" and untracked:
                # an edit inside a reference-list entry: the reference list is compared with volume.bib as a whole
                # (the note under the Bibliography heading), not entry by entry
                for h in para_hunks(para):
                    result.changes.append(ChangeReport(where, h.deleted, h.inserted, h.author, h.date, True,
                                                       "bibliography entry: see the note under the Bibliography heading"))
                continue
            if idx is None and not norm_plain(para.old).strip() and not para.in_table and (
                    untracked == "apply" or untracked is True) and (
                    "bibliograph" in (para.style or "").lower() or para.story == "footnote" or para.story == "body"):
                # a paragraph (or footnote) that exists only because the co-editor typed it in with Track Changes: the
                # untracked pass below inserts it as real text, together with its notes. (The bibliography is
                # handled by untracked_bib.)
                continue
            if idx is None and para.story == "footnote" and not norm_plain(para.new).strip():
                # a note deleted outright that the markdown no longer has
                result.changes.append(ChangeReport(where, para.old, "", "", "", True, "the markdown no longer has this note"))
                continue
            if idx is None:
                for h in para_hunks(para):
                    result.changes.append(ChangeReport(where, h.deleted, h.inserted, h.author, h.date, False,
                                                       "no matching paragraph in the markdown"))
                    note_ = (f'<!-- CHANGE not applied (no matching paragraph) -- {h.author} {h.date}: '
                             f'delete "{_no_close(h.deleted)}" insert "{_no_close(h.inserted)}" -->')
                    unplaced_blocks.append(note_)
                    nomatch.append((note_, h.inserted, result.changes[-1]))
                continue
            before_new = set(used_new_notes)
            removed_keys: set = set()
            reports, leftovers = apply_hunks_to_block(blocks[idx], para, where, new_note_keys, used_new_notes,
                                                      dead_notes=note_map, removed_keys=removed_keys)
            result.changes.extend(reports)
            for k_ in removed_keys:
                # a footnote whose last reference was deleted: its definition goes too
                if k_ in key_to_idx and not any(f"[^{k_}]" in b_.text for b_ in blocks if b_.kind == "para"):
                    d_ = blocks[key_to_idx[k_]]
                    if d_.kind == "def":
                        d_.text, d_.kind = "", "dropped"
                        handled_notes.update(nid_ for nid_, kk_ in note_map.items() if kk_ == k_)
            if leftovers:
                target = unit_end(blocks, idx) if para.story == "body" else idx
                insertions.setdefault(target, []).extend(leftovers)
            for nid in sorted(used_new_notes - before_new, key=lambda x: model.note_order.index(x)):
                key = new_note_keys[nid]
                insertions.setdefault(unit_end(blocks, idx), []).append(
                    f"[^{key}]: {to_md(model.note_new(nid))}")
                note_map[nid] = key
                handled_notes.add(nid)
            if (para.mark_del is not None and para.story == "body" and blocks[idx].kind == "para"
                    and not norm_plain(para.new).strip() and not blocks[idx].norm()[0].strip()):
                # the whole paragraph was deleted with Track Changes (text and paragraph mark): drop its block
                blocks[idx].text, blocks[idx].kind = "", "dropped"
                result.changes.append(ChangeReport(where, "¶", "", para.mark_del[0], para.mark_del[1], True))
                continue
            if para.mark_del is not None and para.story == "body":
                # the paragraph mark was deleted with Track Changes: this paragraph joins the next one
                nxt = next((q for q in body_paras[body_paras.index(para) + 1:]), None) if para in body_paras else None
                j = None
                if nxt is not None and not norm_plain(nxt.old).strip() and not norm_plain(nxt.new).strip():
                    # the paragraph mark was deleted into an EMPTY paragraph: nothing to join
                    result.changes.append(ChangeReport(where, "¶", "", para.mark_del[0], para.mark_del[1], True,
                                                       "joins an empty paragraph"))
                    continue
                if nxt is not None:
                    j, _ = best_para_block(norm_plain(nxt.old), blocks, idx + 1)
                ok = j is not None and j > idx and all(b.kind != "para" for b in blocks[idx + 1:j]) \
                    and not any(b.kind == "para" and not b.text.strip() for b in blocks[idx + 1:j])
                author, date = para.mark_del
                if ok:
                    joins.append((idx, j, nxt))
                    result.changes.append(ChangeReport(where, "¶", "", author, date, True))
                else:
                    result.changes.append(ChangeReport(where, "¶", "", author, date, False,
                                                       "the paragraph it joins isn't the next paragraph in the markdown"))
                    jnote = (f"<!-- CHANGE not applied (the paragraph it joins isn't the next paragraph in the markdown) -- "
                             f"{author} {date}: paragraph break deleted after {_no_close(_ctx(norm_plain(para.new), max(0, len(norm_plain(para.new)) - 30), len(norm_plain(para.new))))} -->")
                    insertions.setdefault(unit_end(blocks, idx), []).append(jnote)
                    joinnotes.append((jnote, idx, para, nxt, result.changes[-1]))

    # paragraphs joined by a tracked deletion of their paragraph mark: text goes into the first block, the second drops out
    # (footnote definitions under either stay where they are). Done after all hunks are placed, last join first.
    merged_model_paras = {}
    for i_, j_, nxt_ in sorted(joins, key=lambda x: -x[0]):
        blocks[i_].text = blocks[i_].text.rstrip("\n") + blocks[j_].text
        blocks[j_].text, blocks[j_].kind = "", "dropped"
    if joins:
        # the docx paragraph pairs behave as one for the comparison below
        gone = {id(n) for _, _, n in joins}
        first_of = {id(n): next(q for q in body_paras if q.mark_del is not None and
                                body_paras.index(q) + 1 == body_paras.index(n)) for _, _, n in joins}
        newparas = []
        for q in model.paras:
            if id(q) in gone:
                f_ = first_of[id(q)]
                f_.segments = f_.segments + q.segments
                f_.refs = f_.refs + q.refs
                f_.mark_del = q.mark_del
                continue
            newparas.append(q)
        model.paras = newparas
        body_paras = [q for q in model.paras if q.story == "body"]

    # ---- edits made without Track Changes ------------------------------------
    if untracked:
        import untracked_edits
        ur = untracked_edits.find_untracked(docx_path, model, blocks, note_map, untracked,
                                            accepted=apply_changes, md_text=md_text, stem=stem, sent=sent,
                                            handled_notes=handled_notes)
        result.untracked = ur
        for k, v in ur.insertions.items():
            insertions.setdefault(k, []).extend(v)
        unplaced_blocks.extend(ur.unplaced)

    # a tracked change that found no paragraph of its own may still have been carried out by the untracked pass (a
    # sentence the markdown had in a longer paragraph, or text of a paragraph the docx split): if its inserted text is
    # now in the chapter, the note is noise
    if nomatch:
        hay = norm_plain(" ".join([b.text for b in blocks if b.kind != "dropped"] +
                                  [t for v in insertions.values() for t in v]))
        for note_, ins_, rep_ in nomatch:
            n_ = norm_plain(ins_)
            if len(n_) >= 20 and n_ in hay and note_ in unplaced_blocks:
                unplaced_blocks.remove(note_)
                rep_.applied, rep_.reason = True, "carried out by the untracked-edit pass"

    # a paragraph join that could not be done by itself is noise when the chapter already reads as the docx does: the
    # docx paragraph's end and the next paragraph's start sit together in one markdown paragraph
    if joinnotes:
        pnorms = [norm_plain(b.text) for b in blocks if b.kind == "para"]
        for note_, bi_, para_, nxt_, rep_ in joinnotes:
            a_ = norm_plain(para_.new)[-40:]
            b_ = norm_plain(nxt_.new)[:40] if nxt_ is not None else ""
            if len(a_) >= 20 and len(b_) >= 20 and any(a_ in t and b_ in t and t.find(a_) < t.find(b_) for t in pnorms):
                if note_ in insertions.get(bi_, []):
                    insertions[bi_].remove(note_)
                rep_.applied, rep_.reason = True, "the chapter already reads as the docx does here"

    # ---- comments --------------------------------------------------------
    cursor = 0
    body_idx_of: dict[str, int] = {}
    for node in threads:
        target: int | None = None
        note_key: str | None = None
        score = 1.0

        if node.story == "footnote" and node.note_id is not None:
            note_key = note_map.get(node.note_id)
            if note_key:
                target = key_to_idx.get(note_key)
        elif not node.anchor_text.strip() or len(node.anchor_text.strip()) <= 3:
            # anchored on a footnote reference marker only (comments.lua's convention)
            for rid in node.ref_note_ids:
                k = note_map.get(rid)
                if k and k in key_to_idx:
                    note_key, target = k, key_to_idx[k]
                    break

        approx = False
        if target is None and not (node.story == "footnote"):
            if node.para is not None:
                idx, score = best_para_block(norm_plain(node.para.new), blocks, cursor)
                if idx is not None:
                    target = unit_end(blocks, idx)
                    cursor = idx
            if target is None and node.anchor_text.strip():
                norms = [b.norm()[0] if b.kind == "para" else "" for b in blocks]
                idx = find_best_paragraph(node.anchor_text, norms, cursor=cursor)
                if idx is not None:
                    target, score = unit_end(blocks, idx), 0.0
                    cursor = idx
                    result.warnings.append(
                        f'placed by anchor phrase only ("{node.anchor_text[:50]}") -- '
                        f"the paragraph text didn't match; check it")
            if target is None and node.para is not None:
                idx = nearest_preceding_match(node.para)
                if idx is not None:
                    target, score, approx = unit_end(blocks, idx), 0.0, True
                    result.warnings.append(
                        f'approximate position for {node.author}\'s comment on "{node.anchor_text[:50]}": '
                        f"that paragraph is no longer in the markdown, so it sits after the nearest "
                        f"preceding paragraph that is")

        block = render_block(node, note_key, approx)
        if target is None:
            unplaced_blocks.append(block)
        else:
            insertions.setdefault(target, []).append(block)
            result.placed += 1
            if 0 < score < LOW_CONFIDENCE:
                result.warnings.append(
                    f'low-confidence placement (paragraph match {score:.2f}) for {node.author}: '
                    f'"{node.anchor_text[:50]}"')

    # ---- assemble ------------------------------------------------------------
    out: list[Block] = []
    for i, b in enumerate(blocks):
        if b.kind == "dropped":
            if insertions.get(i) and out:
                out[-1].sep = out[-1].sep if out[-1].sep.count("\n") >= 2 else "\n\n"
            for txt in insertions.get(i, []):
                out.append(Block("html", txt, "\n\n"))
            continue
        out.append(b)
        for txt in insertions.get(i, []):
            orig_sep = out[-1].sep
            out[-1].sep = orig_sep if orig_sep.count("\n") >= 2 else "\n\n"
            out.append(Block("html", txt, orig_sep if orig_sep.count("\n") >= 2 else "\n\n"))
    text = join_blocks(out)
    if not text.endswith("\n") and not unplaced_blocks:
        pass
    if unplaced_blocks:
        text = text.rstrip("\n") + "\n\n## Unplaced review comments\n\n" + "\n\n".join(unplaced_blocks) + "\n"

    for x in newly_resolved:
        pat = re.compile(r"(\*\*" + re.escape(x.author) + r"\*\*\s*\(" + re.escape((x.date or "")[:16])
                         + r"[^)]*\))(?!\s*\[RESOLVED\])(\s*:)")
        text, n_sub = pat.subn(r"\1 [RESOLVED]\2", text, count=1)
        result.resolved_synced += n_sub

    result.text = text
    result.unplaced = sum(1 for u in unplaced_blocks if u.startswith("<!-- REVIEW"))
    return result


# ---------------------------------------------------------------------------
# Centered paragraphs
#
# A centered paragraph is written in the markdown as a fenced div
# (style/filters/centered.lua turns it into the "Centered" Word style / a LaTeX
# center environment):
#
#     ::: center
#     Scientists
#     :::
#
# `make ingest` sets this up from centered Word paragraphs; `make import` keeps
# it in step with centering added or removed in a returned docx.
# ---------------------------------------------------------------------------

CENTER_OPEN = "::: center"
_CENTER_FIRST = re.compile(r"^:{3,}[ \t]*(?:center|\{\.center\}|\{custom-style=\"Centered\"\})[ \t]*$")
_CENTER_SKIP_STYLES = ("heading", "title", "subtitle", "author", "affiliation", "date", "abstract", "chaptermeta",
                       "chapter meta", "toc", "header", "footer", "bibliography", "compact", "caption",
                       "table", "figure", "acknowledg")
_NOT_WRAPPABLE = re.compile(r"(?::{3,}|\||!\[|[-*+]\s|\d+[.)]\s|<|#|>|\s*[+=-]{3,}|\[\^)")


def is_centered_block(text: str) -> bool:
    return bool(_CENTER_FIRST.match(text.lstrip().split("\n", 1)[0]))


def wrap_centered(text: str) -> str:
    return f"{CENTER_OPEN}\n{text.strip()}\n:::"


def unwrap_centered(text: str) -> str:
    lines = text.strip().split("\n")
    if lines and _CENTER_FIRST.match(lines[0]) and lines[-1].strip() == ":::":
        return "\n".join(lines[1:-1])
    return text


def _wrappable(b: "Block") -> bool:
    if b.kind != "para" or is_centered_block(b.text):
        return False
    first = b.text.lstrip()
    if _NOT_WRAPPABLE.match(first) or "|" in first.split("\n", 1)[0]:
        return False
    return not re.match(r"\s+\S", b.text) or not re.search(r"\S {3,}\S", b.text)


def centering_pass(model: DocModel, blocks: list, apply: bool) -> tuple[dict, list, int]:
    """Compare which body paragraphs are centered in the docx with which markdown
    paragraphs are wrapped in the Centered div. apply=True edits `blocks`
    (wraps / unwraps); otherwise returns <!-- CHANGE untracked --> notes.
    Returns (insertions {block index: [notes]}, [ChangeReport], count)."""
    insertions: dict[int, list[str]] = {}
    changes: list[ChangeReport] = []
    n = 0

    body = []
    for p in model.paras:
        if p.story != "body" or p.in_table or p.listed:
            continue
        st = (p.style or "").lower()
        if any(part in st for part in _CENTER_SKIP_STYLES):
            continue
        text = p.new.replace(FN_MARK, "").replace(PG_MARK, "")
        norm = norm_plain(text)
        if norm:
            body.append((p, norm))

    # 1. centered in the docx, not wrapped in the markdown
    cursor = 0
    for p, norm in body:
        if p.align != "center":
            continue
        idx, score = best_para_block(norm, blocks, cursor)
        if idx is None or score < 0.92:
            continue
        cursor = idx
        b = blocks[idx]
        if not _wrappable(b):
            continue
        n += 1
        shown = norm[:60]
        if apply:
            b.text = wrap_centered(b.text)
            changes.append(ChangeReport("the body text", "", "[centered] " + shown, "(untracked)", "", True))
        else:
            insertions.setdefault(unit_end(blocks, idx), []).append(
                f'<!-- CHANGE untracked (not applied): "{shown}" is centered in the returned docx -- wrap it in '
                f'{CENTER_OPEN} ... ::: to keep that -->')
            changes.append(ChangeReport("the body text", "", "[centered] " + shown, "(untracked)", "", False,
                                        "report mode"))

    # 2. wrapped in the markdown, but the docx paragraph is not centered any more
    for idx, b in enumerate(blocks):
        if b.kind != "para" or not is_centered_block(b.text):
            continue
        md_norm = b.norm()[0].strip()
        if not md_norm:
            continue
        for p, norm in body:
            if norm == md_norm or (len(md_norm.split()) >= 3 and similarity(norm, md_norm) >= 0.98):
                if p.align != "center":
                    n += 1
                    shown = md_norm[:60]
                    if apply:
                        b.text = unwrap_centered(b.text)
                        changes.append(ChangeReport("the body text", "[centered] " + shown, "", "(untracked)", "", True))
                    else:
                        insertions.setdefault(unit_end(blocks, idx), []).append(
                            f'<!-- CHANGE untracked (not applied): "{shown}" is no longer centered in the returned '
                            f'docx -- remove the {CENTER_OPEN} wrapper to follow -->')
                        changes.append(ChangeReport("the body text", "[centered] " + shown, "", "(untracked)", "",
                                                    False, "report mode"))
                break
    return insertions, changes, n


def center_into_text(docx_path: Path, md_text: str) -> tuple[str, int]:
    """Ingest: wrap the markdown paragraphs that are centered in the docx."""
    with zipfile.ZipFile(docx_path) as z:
        model = extract_anchors(z, parse_comments(z))
    blocks = parse_blocks(md_text)
    _, _, n = centering_pass(model, blocks, apply=True)
    return join_blocks(blocks), n


def merge_comments_into_text(
    docx_path: Path, md_text: str, existing_text: str | None = None
) -> tuple[str, int, int, int]:
    """Backwards-compatible wrapper (ingest_docx.py, import_review.py):
    comments only. Returns (new_text, n_placed, n_unplaced, n_skipped_duplicate)."""
    r = merge_docx_into_text(docx_path, md_text, existing_text, apply_changes=False)
    return r.text, r.placed, r.unplaced, r.skipped


# ---------------------------------------------------------------------------
# Revisions that are already in the markdown
# ---------------------------------------------------------------------------
# A docx we sent out may itself carry tracked changes: `make chapter-docx-tracked`
# stamps its baseline->current diff with the author "pipeline", and
# `make chapter-docx-word-compare` (Word's Compare) with your own Word user
# name. Those revisions are already in the markdown, so on import they must
# count as accepted -- otherwise the untracked-edit check compares the
# *pre-change* text with the chapter and reports every edit since the
# baseline in reverse, and applying them fails. accept_revisions_by() writes
# a temporary copy of the docx with those authors' revisions accepted; every
# other reviewer's tracked changes are left exactly as they are.

BUILD_REVISION_AUTHORS = ("pipeline",)


def _author_matcher(authors):
    names = {a.strip().casefold() for a in authors if a and a.strip()}
    def match(author: str) -> bool:
        a = re.sub(r"\s*\[\d+\]$", "", (author or "").strip()).casefold()   # Word Compare's "Name [2]"
        return a in names
    return match


def detect_own_revisions(docx_path: Path, md_text: str, min_hunks: int = 8) -> dict:
    """Authors whose tracked changes are ALREADY in the markdown -> {author: (share, hunks checked)}.

    The usual case: a Word-Compare / "tracked changes" copy that shows your own edits since the last round, under your
    own name, and then the co-author's changes on top. Your edits are in the chapter already; importing them again
    produces hundreds of "no matching paragraph" notes. An author counts as "own" when most of what they inserted is
    found in the markdown and most of what they deleted is not (>= 75% of at least 5 checkable deletions, or of `min_hunks` insertions when there are fewer deletions)."""
    try:
        with zipfile.ZipFile(docx_path) as z:
            model = extract_anchors(z, parse_comments(z))
    except Exception:
        return {}
    hay = norm_with_map(unicodedata.normalize("NFC", md_text), md=True)[0]
    per: dict = {}
    for para in model.paras:
        for h in para_hunks(para):
            a = re.sub(r"\s*\[\d+\]$", "", h.author or "").strip()
            if not a:
                continue
            ins_n = norm_plain(h.inserted.replace(FN_MARK, ""))
            del_n = norm_plain(h.deleted.replace(FN_MARK, ""))
            r = per.setdefault(a, {"ins": [0, 0], "del": [0, 0]})
            if len(ins_n) >= 12:
                r["ins"][1] += 1
                r["ins"][0] += ins_n in hay
            if len(del_n) >= 12:
                r["del"][1] += 1
                r["del"][0] += del_n not in hay
    out = {}
    for a, r in per.items():
        n_ins, n_del = r["ins"][1], r["del"][1]
        # deleted text the markdown no longer has is the strong signal (text that is still there is a pending change);
        # inserted text found in the markdown is weaker evidence (the chapter may have been edited since), so it only
        # decides when there are too few deletions to judge by
        if n_del >= 5:
            share, n = r["del"][0] / n_del, n_del
        elif n_ins >= min_hunks:
            share, n = r["ins"][0] / n_ins, n_ins
        else:
            continue
        if share >= 0.75:
            out[a] = (share, n)
    return out


_CRITIC_SPAN = re.compile(r"\{\+\+(.*?)\+\+\}|\{--(.*?)--\}|\{~~(.*?)~>(.*?)~~\}", re.S)


def _own_suggestions(texts) -> dict:
    """The suggestions the chapter had when the docx was made -> {(added, deleted), normalised: (before, between, after)},
    the marks to put back around them. An addition or deletion over several paragraphs is one tracked change per
    paragraph in the docx (criticmarkup.lua), so its marks are shared out over the pieces."""
    out: dict = {}

    def norm(t):
        return norm_with_map(unicodedata.normalize("NFC", t), md=True)[0].strip()

    for t in texts:
        for m in _CRITIC_SPAN.finditer(t):
            if m.group(3) is not None:
                out.setdefault((norm(m.group(4)), norm(m.group(3))), ("{~~", "~>", "~~}"))
                continue
            ins = m.group(1) is not None
            mark = "++" if ins else "--"
            pieces = re.split(r"\n[ \t]*\n\s*", m.group(1) if ins else m.group(2))
            for i, p in enumerate(pieces):
                k = norm(p)
                if k:
                    out.setdefault((k, "") if ins else ("", k), ("{" + mark if i == 0 else "", "",
                                                                 mark + "}" if i == len(pieces) - 1 else ""))
    return out


def keep_own_suggestions(docx_path: Path, texts, out_dir: Path) -> tuple[Path, int]:
    """Copy of docx_path (in out_dir) in which the tracked changes that are the chapter's own open suggestions are
    plain text with their CriticMarkup marks again, as in the markdown. They went out as tracked changes and are no
    news when they come back. What the co-editor changed inside a suggestion stays a tracked change of theirs.
    Returns (path, how many); the original path if there were none."""
    known = _own_suggestions(texts)
    if not known:
        return docx_path, 0
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    REV, SPACE = (W + "ins", W + "del"), "{http://www.w3.org/XML/1998/namespace}space"
    PASS = {W + t for t in ("bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentRangeEnd", "proofErr")}

    def said(el, who) -> str:
        """The words of a tracked change as `who` wrote it, whatever others did inside it since."""
        out_ = []
        for t in el.iter(W + "t", W + "delText"):
            up = t.getparent()
            while up is not el and not (up.tag == W + "ins" and up.get(W + "author") != who):
                up = up.getparent()
            if up is el:
                out_.append(t.text or "")
        return "".join(out_)

    def mark(text):
        r = etree.Element(W + "r")
        t = etree.SubElement(r, W + "t")
        t.text = text
        t.set(SPACE, "preserve")
        return r

    parts, count = {}, 0
    with zipfile.ZipFile(docx_path) as z:
        names = z.namelist()
        for name in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml"):
            if name not in names:
                continue
            root = etree.fromstring(z.read(name))
            changed = False
            for p in list(root.iter(W + "p")):
                kids, i = list(p), 0
                while i < len(kids):
                    if kids[i].tag not in REV:
                        i += 1
                        continue
                    who = kids[i].get(W + "author", "")
                    added = deleted = ""
                    mine, best = [], None
                    for el in kids[i:]:
                        if el.tag in REV and el.get(W + "author", "") == who:
                            if el.tag == W + "del" and added:
                                break                                    # old before new: another suggestion starts here
                            if el.tag == W + "ins":
                                added += said(el, who)
                            else:
                                deleted += said(el, who)
                            mine.append(el)
                            key = (norm_plain(unicodedata.normalize("NFC", added)).strip(),
                                   norm_plain(unicodedata.normalize("NFC", deleted)).strip())
                            if key in known:
                                best = (list(mine), known[key])
                        elif el.tag not in REV and el.tag not in PASS:
                            break
                    if best is None:
                        i += 1
                        continue
                    els, (before, between, after) = best
                    i = kids.index(els[-1]) + 1
                    count, changed = count + 1, True
                    first_ins = next((e for e in els if e.tag == W + "ins"), None)
                    if after:
                        els[-1].addnext(mark(after))
                    if between and first_ins is not None:
                        first_ins.addprevious(mark(between))
                    if before:
                        els[0].addprevious(mark(before))
                    for el in els:
                        if el.tag == W + "del":
                            for t in el.iter(W + "delText"):
                                t.tag = W + "t"
                        for child in list(el):
                            el.addprevious(child)
                        p.remove(el)
            if changed:
                parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        if not parts:
            return docx_path, 0
        out = out_dir / docx_path.name
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
            for item in z.infolist():
                zo.writestr(item, parts.get(item.filename, z.read(item.filename)))
    return out, count


def settle_suggestions(docx_path: Path, md_text: str, stem: str) -> tuple[str, int, int]:
    """The chapter's own suggestions that the co-editor accepted or rejected in Word, settled the same way in the
    markdown -> (markdown, accepted, rejected). `docx_path` is keep_own_suggestions' copy: a suggestion still open there
    has its marks. Only suggestions that were in the version sent count (one made here since is not in the docx, and
    not rejected either). Which way one went is read from the paragraph: the reading that is closest to the docx."""
    import sent_version
    with zipfile.ZipFile(docx_path) as z:
        model = extract_anchors(z, {})
    paras = [norm_plain(unicodedata.normalize("NFC", p.old.replace(FN_MARK, ""))).strip() for p in model.paras]
    paras = [p for p in paras if p]
    snaps = sorted((sent_version.SENT / stem).glob("*.md"), reverse=True)
    if not paras or not snaps or not _CRITIC_SPAN.search(md_text):
        return md_text, 0, 0
    sv = sent_version.locate(stem, paras, md_text)
    sent = set(_own_suggestions([sv.md_text if sv is not None else snaps[0].read_text(encoding="utf-8")]))
    marks = re.compile("[\ue010-\ue016]")
    still = "\n".join(p for p in paras if marks.search(p))

    def norm(t):
        return norm_with_map(unicodedata.normalize("NFC", t), md=True)[0].strip()

    def near(t) -> float:
        n = norm(t)
        if not n:
            return 0.0
        words = set(n.split())
        best = 0.0
        for p in paras:
            if len(words & set(p.split())) >= 0.4 * len(words):
                best = max(best, difflib.SequenceMatcher(None, n, p, autojunk=False).ratio())
        return best

    def parts(m):
        if m.group(3) is not None:
            return m.group(4), m.group(3)                    # accepted, rejected
        return (m.group(1), "") if m.group(1) is not None else ("", m.group(2))

    def is_open(m) -> bool:
        ks = _own_suggestions([m.group(0)])
        if not ks or not any(k in sent for k in ks):
            return True                                      # not in what was sent: nothing was decided about it
        first = norm(re.split(r"\n[ \t]*\n", m.group(0))[0])
        return first in still

    edits, n_acc, n_rej = [], 0, 0
    pos = 0
    bounds = []                                              # paragraphs, with a suggestion over several kept whole
    spans = list(_CRITIC_SPAN.finditer(md_text))
    for br in re.finditer(r"\n[ \t]*\n+", md_text):
        if not any(m.start() < br.start() < m.end() for m in spans):
            bounds.append((pos, br.start()))
            pos = br.end()
    bounds.append((pos, len(md_text)))
    for a, b in bounds:
        ms = [m for m in spans if a <= m.start() < b]
        if not ms or not any(not is_open(m) for m in ms):
            continue
        text = md_text[a:b]
        todo = [m for m in ms if not is_open(m)]

        def read(choice) -> str:
            out_, at = [], a
            for m in ms:
                out_.append(md_text[at:m.start()])
                at = m.end()
                if m in choice:
                    out_.append(parts(m)[0 if choice[m] else 1])
                    sig = re.match(r"\{>>@[^<]*<<\}", md_text[at:b])
                    at += sig.end() if sig else 0
                else:
                    out_.append(m.group(0))
            return "".join(out_) + md_text[at:b]

        rest = re.sub(r"\{>>@[^<]*<<\}", "", _CRITIC_SPAN.sub("", text)).strip()
        if len(ms) == 1 and not re.search(r"\w", rest):       # the whole paragraph (or several) is the suggestion
            yes, no = parts(ms[0])
            seen = [near(re.split(r"\n[ \t]*\n", t)[0]) >= 0.9 if t.strip() else None for t in (yes, no)]
            took = seen[0] if seen[0] is not None else not seen[1]
            if seen[0] is False and seen[1] is False:
                continue                                     # neither text is there: leave it for a person
            choice = {ms[0]: took}
        else:
            choice = {m: True for m in todo}
            best = near(read(choice))
            flipped = near(read({m: False for m in todo}))
            if flipped > best:
                choice, best = {m: False for m in todo}, flipped
            for m in todo:                                   # one by one from the better of all / none
                trial = {**choice, m: not choice[m]}
                r = near(read(trial))
                if r > best:
                    choice, best = trial, r
            if best < 0.75:
                continue
        edits.append((a, b, read(choice)))
        n_acc += sum(choice.values())
        n_rej += len(choice) - sum(choice.values())
    for a, b, new in reversed(edits):
        new = re.sub(r"(?<=\S)  +(?=\S)", " ", new) if new.strip() else ""
        if new:
            md_text = md_text[:a] + new + md_text[b:]
        else:
            md_text = md_text[:a].rstrip("\n") + "\n\n" + md_text[b:].lstrip("\n")
    return md_text, n_acc, n_rej


def accept_revisions_by(docx_path: Path, authors, out_dir: Path) -> tuple[Path, dict]:
    """Copy of docx_path (in out_dir) with every tracked change by `authors`
    accepted. Returns (path, {author: n}); the original path if there were none."""
    import collections
    is_own = _author_matcher(authors)
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    counts = collections.Counter()
    parts = {}
    with zipfile.ZipFile(docx_path) as z:
        names = z.namelist()
        for name in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml"):
            if name not in names:
                continue
            root = etree.fromstring(z.read(name))
            changed = False
            merge_into = []                     # paragraphs whose own paragraph mark was deleted
            for el in list(root.iter(W + "ins", W + "del", W + "moveFrom", W + "moveTo")):
                author = el.get(W + "author", "")
                if not is_own(author):
                    continue
                parent = el.getparent()
                if parent is None:
                    continue
                counts[re.sub(r"\s*\[\d+\]$", "", author)] += 1
                changed = True
                if parent.tag == W + "rPr" and (parent.getparent() is None or parent.getparent().tag != W + "pPr"):
                    # the OLD properties recorded inside a w:rPrChange (a formatting change), not a live revision
                    changed = changed or False
                    counts[re.sub(r"\s*\[\d+\]$", "", author)] -= 1
                    continue
                if parent.tag == W + "rPr":     # a paragraph-mark revision
                    if el.tag in (W + "del", W + "moveFrom"):
                        p = parent.getparent()
                        while p is not None and p.tag != W + "p":
                            p = p.getparent()
                        if p is not None:
                            merge_into.append(p)
                    parent.remove(el)
                    continue
                if el.tag in (W + "ins", W + "moveTo"):
                    i = parent.index(el)
                    for child in list(el):
                        parent.insert(i, child)
                        i += 1
                parent.remove(el)
            # accepting a deleted paragraph mark joins the paragraph with the next one
            for p in reversed(merge_into):
                nxt = p.getnext()
                if nxt is None or nxt.tag != W + "p" or p.getparent() is None:
                    continue
                for child in list(nxt):
                    if child.tag != W + "pPr":
                        p.append(child)
                nxt.getparent().remove(nxt)
            if changed:
                parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
        if not parts:
            return docx_path, {}
        out = out_dir / docx_path.name
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
            for item in z.infolist():
                zo.writestr(item, parts.get(item.filename, z.read(item.filename)))
    return out, dict(counts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--docx", required=True, type=Path)
    ap.add_argument("--md", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--no-apply-changes", action="store_true",
                    help="comments only; leave tracked changes in the docx alone")
    ap.add_argument("--untracked", nargs="?", const="report", default="report",
                    choices=("report", "apply", "off"),
                    help="also look for edits made WITHOUT Track Changes (typed-over text, deleted sentences, "
                    "new/deleted paragraphs, paragraph breaks). On by default: 'report' only leaves "
                    "<!-- CHANGE untracked --> notes; 'apply' also applies word-level edits, paragraph "
                    "breaks and new paragraphs; 'off' skips the check. See scripts/roundtrip/untracked_edits.py")
    ap.add_argument("--sent", default="auto", metavar="auto|off|FILE",
                    help="the version of the chapter that was SENT as the docx, so edits made in the markdown "
                    "since then are not mistaken for the co-editor's. auto (default): the best match among the "
                    "sent-version snapshots (sent/), git history and the current markdown; FILE: a markdown file; "
                    "off: compare with the current markdown only. See scripts/roundtrip/sent_version.py")
    ap.add_argument("--keep-resolved", action="store_true",
                    help="also re-add comment threads resolved in Word that are no longer in the chapter "
                    "(by default they are skipped: they were dealt with and deleted after an earlier round)")
    ap.add_argument("--own-revisions", action="append", default=[], metavar="AUTHOR",
                    help="tracked changes by this author are already in the markdown (e.g. your name, for a "
                    "Word-Compare copy you sent out) and count as accepted; repeatable. Changes by "
                    f"{', '.join(BUILD_REVISION_AUTHORS)!r} (the pandoc tracked build) always count as accepted.")
    ap.add_argument("--no-auto-own", action="store_true",
                    help="don't detect tracked changes whose text is already in the markdown (see --own-revisions)")
    args = ap.parse_args()

    md_text = args.md.read_text(encoding="utf-8")
    import tempfile
    tmp = tempfile.TemporaryDirectory()
    from project import SENT
    sent_texts = [f.read_text(encoding="utf-8") for f in sorted((SENT / args.md.stem).glob("*.md"), reverse=True)]
    for d_ in ("a", "b"):
        (Path(tmp.name) / d_).mkdir()
    source, n_sugg = keep_own_suggestions(args.docx, [md_text] + sent_texts, Path(tmp.name) / "a")
    if n_sugg:
        print(f"{n_sugg} of the chapter's own suggestions came back open: left as they are.")
    if not args.no_apply_changes:
        md_text, n_acc, n_rej = settle_suggestions(source, md_text, args.md.stem)
        if n_acc or n_rej:
            print(f"the chapter's own suggestions settled in the docx: {n_acc} accepted, {n_rej} rejected.")
    import rendered
    rendered.load(args.md.stem, md_text)
    own = list(BUILD_REVISION_AUTHORS) + [a for v in args.own_revisions for a in v.split(",")]
    if not args.no_auto_own:
        for a_, (share_, n_) in detect_own_revisions(source, md_text).items():
            if not _author_matcher(own)(a_):
                own.append(a_)
                print(f"tracked changes by {a_} are already in the markdown ({share_:.0%} of {n_} checkable changes "
                      f"match it): treated as accepted. Pass --no-auto-own to import them anyway.")
    docx, own_counts = accept_revisions_by(source, own, Path(tmp.name) / "b")
    if own_counts:
        print("tracked changes treated as already in the markdown (accepted, not re-applied or reported): "
              + ", ".join(f"{n} by {a}" for a, n in own_counts.items()))
    sent_arg = args.sent
    if sent_arg not in ("auto", "off"):
        import sent_version
        sent_arg = sent_version.from_text(Path(sent_arg).read_text(encoding="utf-8"), f"file {sent_arg}")
    r = merge_docx_into_text(docx, md_text, apply_changes=not args.no_apply_changes,
                             untracked=None if args.untracked == "off" else args.untracked, stem=args.md.stem,
                             keep_resolved=args.keep_resolved, sent=sent_arg)
    args.out.write_text(r.text, encoding="utf-8")

    print(f"{r.placed + r.unplaced} top-level comment thread(s) found: {r.placed} placed, {r.unplaced} unplaced.")
    if r.skipped:
        print(f"{r.skipped} already present in the chapter (as an .editorial/.to-author span or a REVIEW block) -- skipped as duplicates.")
    if r.resolved_dropped:
        print(f"{r.resolved_dropped} resolved thread(s) no longer in the chapter -- skipped, not re-added "
              f"(--keep-resolved to keep them).")
    if r.generated_dropped:
        print(f"{r.generated_dropped} pipeline note(s) ({', '.join(sorted(GENERATED_COMMENT_AUTHORS))}) "
              f"in the docx -- skipped; the chapter keeps its own.")
    if r.resolved_synced:
        print(f"{r.resolved_synced} existing REVIEW message(s) newly marked [RESOLVED] (resolved in Word since the last round).")
    if not args.no_apply_changes:
        applied = [c for c in r.changes if c.applied]
        left = [c for c in r.changes if not c.applied]
        print(f"tracked changes: {len(applied)} applied in place, {len(left)} left as <!-- CHANGE --> notes.")
        for c in applied:
            print(f'  applied  {c.author} {c.date[:10]} in {c.where}: "{c.deleted}" -> "{c.inserted}"')
        for c in left:
            print(f'  NOT applied ({c.reason}) {c.author} in {c.where}: "{c.deleted}" -> "{c.inserted}"')
    u = r.untracked
    if u is not None:
        if u.withheld:
            print(f"untracked edits: NOT CHECKED -- {u.withheld}")
        else:
            print(f"untracked edits ({args.untracked}): {u.modified} paragraph(s)/note(s) edited, "
                  f"{u.new_paras} new paragraph(s), {u.new_notes} new footnote(s), "
                  f"{u.splits} paragraph break(s) added, {u.merges} paragraph(s) joined, "
                  f"{u.missing} markdown paragraph(s) with no counterpart in the docx"
                  + (f"; {u.centering} paragraph(s) centered/un-centered." if u.centering else "."))
            if u.sent is not None:
                print(f"  compared with the version that was sent: {u.sent.label} "
                      f"({u.sent.score}/{u.sent.total} docx paragraphs reproduced verbatim); "
                      f"{u.md_only} difference(s) exist only because the markdown changed since, ignored"
                      + (f"; {u.both} paragraph(s) edited in BOTH (reported hunks are the docx's own)." if u.both else "."))
            elif args.sent != "off":
                print("  sent version: not found (no snapshot, no matching git revision) -- every difference "
                      "between docx and markdown is reported, including your own edits since sending")
            for c in u.changes:
                if c.deleted or c.inserted:
                    print(f'  untracked in {c.where}: "{c.deleted[:80]}" -> "{c.inserted[:80]}"')
    b = getattr(u, "bib", None) if u is not None else None
    if b is not None:
        if b.skipped:
            print(f"bibliography: NOT COMPARED -- {b.skipped}")
        else:
            print(f"bibliography: {len(b.new)} new entr{'y' if len(b.new) == 1 else 'ies'}, {len(b.changed)} changed, "
                  f"{len(b.removed)} no longer listed (see the note under the Bibliography heading)")
            if b.drafts and args.untracked == "apply":
                from project import BIB
                d = BIB.parent / "drafts" / f"{args.md.stem}-docx-new-entries.bib"
                d.parent.mkdir(parents=True, exist_ok=True)
                d.write_text("\n\n".join(b.drafts) + "\n", encoding="utf-8")
                print(f"  {len(b.drafts)} draft BibTeX entr{'y' if len(b.drafts) == 1 else 'ies'} written to {d.relative_to(d.parent.parent.parent)} "
                      f"-- check them, then `cat` them onto bib/volume.bib")
            elif b.drafts:
                print(f"  {len(b.drafts)} draft BibTeX entries would be written with UNTRACKED=apply")
    for w in r.warnings:
        print(f"  warning: {w}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
