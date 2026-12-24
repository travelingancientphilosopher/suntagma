#!/usr/bin/env python3
"""
Diff a chapter's current markdown against its saved baseline snapshot
(chapters/.baselines/<id>.md, written automatically by `make ingest` and
resettable with `make baseline CHAPTER=<id>`), and produce a derived
markdown file with the differences marked up as `.tracked-ins` /
`.tracked-del` spans and fenced divs. `style/filters/track-changes.lua`
turns those into real Word tracked changes (w:ins / w:del) when that
derived file is built to docx -- see `make chapter-docx-tracked`.

    python3 scripts/export/build_tracked_md.py --id 16-gourinat-19th-century-philologists

Writes build/_tracked/<id>.md. Frontmatter is NOT diffed -- the current
chapter's frontmatter is used as-is, so pipeline-driven metadata changes
(adding the abstract field, say) never show up as noisy tracked changes;
only body text is compared.

Granularity, and why: paragraphs (blank-line-delimited blocks) are the
unit of comparison. A paragraph that is new or removed outright is
wrapped whole in a `::: {.tracked-ins}` / `::: {.tracked-del}` fenced
div -- this works for ANY block type (heading, table, list, plain
prose), since fenced divs wrap block-level content safely without
touching its internal markdown syntax.

A CHANGED paragraph gets word-level tracked changes -- `[old words]
{.tracked-del}` / `[new words]{.tracked-ins}` inline spans -- when it's
judged "plain prose" (see is_plain_prose()). The word-level tokenizer
(TOKEN_RE) treats `**bold**`, `*italic*`, `_italic_`, `` `code` ``,
citations (`[@key]`), and existing `[text]{.editorial ...}` /
`{.to-author ...}` comment spans as single atomic tokens, so a diff
boundary can land next to one of those but never inside it -- an edit
touching a sentence with an italicized term, or sitting next to an
existing editorial comment, still gets real word-level granularity, not
a whole-paragraph fallback. A `balanced()` marker-count check remains as
a defensive last resort (falls back to whole-paragraph delete-then-
insert if it ever fires), but should rarely trigger given the tokenizer.

When a "replace" span covers more than one paragraph on either side --
e.g. a stretch where several editorial-comment blocks were removed or
consolidated, which shifts everything after them out of exact
alignment -- a second, similarity-based pass (pair_paragraphs()) tries
to re-match individual old/new paragraphs within that span (by
difflib.SequenceMatcher ratio, greedily, highest-similarity first, one
match per paragraph) before falling back. Genuinely unmatched
paragraphs on either side still become whole-paragraph deletes/inserts;
matched pairs get word-level diffing exactly as the 1-to-1 case above.
This is what makes word-level diffing actually fire across a real
editing round with interleaved comment/footnote churn, rather than
only on isolated single-paragraph edits -- a raw exact-match
SequenceMatcher pass alone tends to lump most of a chapter into one
huge replace span the moment a few paragraphs earlier are
inserted/removed, since nothing after that point lines up exactly
anymore.

Before any of the above, strip_internal_only() removes `<!-- REVIEW
-->` comment-thread blocks and a trailing `## Unplaced review
comments` section from BOTH sides. These are internal-only editorial
scratch (see scripts/roundtrip/extract_comments.py / ingest_docx.py) that pandoc
already drops as raw HTML in every build regardless, so stripping them
here changes nothing about the output -- it just stops them from
contributing the same kind of alignment-breaking noise that motivated
the similarity-pairing pass above (a REVIEW block resolved/reworded
between rounds is exactly the "paragraph removed/reworded nearby"
case that used to cascade into whole-chapter replace spans).

Known limitations:
  - headings, tables, and list items are never word-diffed, only
    whole-block (fenced-div wrapped) -- these block types can contain
    structure (table cells, nested list markup) that a text-level word
    diff isn't safe to reach into
  - the similarity-pairing pass only matches paragraphs within the same
    replace span (it doesn't search the whole document), and requires a
    minimum similarity ratio (PAIR_THRESHOLD) -- a paragraph rewritten
    heavily enough to fall below that, or moved across a span boundary,
    still shows as a plain delete + insert
  - moving a paragraph (same text, different position) shows as a
    delete + insert, not a move -- same as most line-based diff tools
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
from pathlib import Path

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import BASELINES, make_target, chapter_path as _chapter_path  # noqa: E402

FRONTMATTER_RE = re.compile(r"^(---\n.*?\n---\n)(.*)$", re.DOTALL)

STRUCTURAL_PREFIXES = ("#", "+", "|", "<!--", "-", "*", ">", ":")

# A pandoc reference-style footnote definition, e.g. "[^6]: text...".
# Must never be word-diffed (splitting inside "[^6]:" breaks the label)
# or wrapped in a fenced div (pandoc requires it at the top level; nested
# in a div, neither the footnote nor the div parses -- see wrap_del()).
FOOTNOTE_DEF_RE = re.compile(r"^\[\^[^\]\n]+\]:")

# Markdown constructs that must never be split mid-syntax by the word-level
# tokenizer below: an existing .editorial/.to-author comment span, a
# citation, bold/italic emphasis, inline code. Longest/most specific
# alternatives first, since regex alternation takes the first match at
# each position.
TOKEN_RE = re.compile(
    r"""
    \[@[^\]\n]+\]                 # citation, e.g. [@smith2020, 15]
    |\[[^\]\n]*\]\{[^}\n]*\}      # bracketed span, e.g. [text]{.editorial ...}
    |\*\*[^*\n]+?\*\*             # bold
    |\*[^*\n]+?\*                 # italic (asterisk)
    |_[^_\n]+?_                   # italic (underscore)
    |`[^`\n]+?`                   # inline code
    |\s+                          # whitespace run
    |\S+                          # anything else (word/punctuation run)
    """,
    re.VERBOSE,
)


# Internal-only editorial scratch, produced by scripts/roundtrip/extract_comments.py
# / ingest_docx.py, never meant to reach any output -- pandoc's docx
# writer already drops raw HTML comments in every build (see README), so
# stripping these before diffing changes nothing about what a reader
# sees; it only keeps them from contributing bogus whole-block
# delete/insert noise to the diff (they're often large, multi-paragraph
# blocks, and a removed/reworded one can knock later paragraphs out of
# alignment the way a few removed REVIEW blocks did on a real chapter).
# `<!-- CHANGE ... -->` blocks are the ones `make import` leaves behind for a
# reviewer's tracked change it could not apply safely -- internal to-dos too.
# `<!-- REVIEW-AUTHOR ... -->` blocks are the author-facing comments: they are
# NOT internal-only. They are kept out of the diff (so they never create
# spurious tracked changes or knock paragraphs out of alignment) and put back
# in the tracked document afterwards -- see take_author_blocks() / restore_author_blocks().
INTERNAL_BLOCK_RE = re.compile(r"<!--\s*(?:REVIEW(?!-AUTHOR)|CHANGE)\b.*?-->", re.DOTALL)
AUTHOR_BLOCK_RE = re.compile(r"<!--\s*REVIEW-AUTHOR\b.*?-->", re.DOTALL)
REVIEW_BLOCK_RE = re.compile(r"<!--\s*(?:REVIEW(?:-AUTHOR)?|CHANGE)\b.*?-->", re.DOTALL)  # any of them
UNPLACED_SECTION_RE = re.compile(
    r"^#{1,6}\s*Unplaced review comments\b.*\Z", re.MULTILINE | re.DOTALL
)


def strip_internal_only(body: str, keep_author: bool = False) -> str:
    """Remove `<!-- REVIEW ... -->` comment-thread blocks and a trailing
    `## Unplaced review comments` section (plus everything after it) from
    a chapter body before diffing -- see the module comment above. Order
    matters: the Unplaced section is stripped whole first (it usually
    contains REVIEW blocks itself), then any remaining REVIEW blocks
    elsewhere in the body."""
    body = UNPLACED_SECTION_RE.sub("", body)
    body = INTERNAL_BLOCK_RE.sub("", body)
    if not keep_author:
        body = AUTHOR_BLOCK_RE.sub("", body)
    return body


_PLACEHOLDER = "\u27e6RA{}\u27e7"
_PLACEHOLDER_RE = re.compile(
    r"(?:^:::+[ \t]*\{\.tracked-ins\}[ \t]*\n+)?^\u27e6RA(\d+)\u27e7[ \t]*\n*(?:^:::+[ \t]*\n)?", re.M
)


def take_author_blocks(body: str) -> tuple[str, list[str]]:
    """Replace each `<!-- REVIEW-AUTHOR -->` block by a one-line placeholder
    paragraph in the same spot, returning (body, the blocks). The placeholder
    is its own paragraph, so the diff just sees one inserted paragraph and
    leaves the paragraphs around it alone."""
    blocks: list[str] = []

    def repl(m):
        blocks.append(m.group(0))
        return _PLACEHOLDER.format(len(blocks) - 1)

    return AUTHOR_BLOCK_RE.sub(repl, body), blocks


def restore_author_blocks(tracked: str, blocks: list[str]) -> str:
    """Put the REVIEW-AUTHOR blocks back where their placeholders ended up,
    dropping the `.tracked-ins` wrapper the diff put around each placeholder."""
    def repl(m):
        return blocks[int(m.group(1))] + "\n\n"

    return _PLACEHOLDER_RE.sub(repl, tracked)


def split_frontmatter(text: str) -> tuple[str, str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return "", text
    return m.group(1), m.group(2)


def split_paragraphs(body: str) -> list[str]:
    # Strip each paragraph's leading/trailing whitespace -- otherwise an
    # incidental trailing newline (e.g. from frontmatter-stripping, or
    # from a paragraph that happens to be last in one version but not
    # the other) makes two textually-identical paragraphs compare as
    # different, which defeats the paragraph-level matcher below.
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


def is_plain_prose(paragraph: str) -> bool:
    stripped = paragraph.lstrip()
    if not stripped or stripped[0] in STRUCTURAL_PREFIXES:
        return False
    if re.match(r"^\d+[.)]\s", stripped):
        return False
    # Pandoc also starts an ordered list from a single/double letter
    # marker ("A.", "a)", ...), not just digits -- confirmed against a
    # real chapter that used "A.  Life and Works", "B.  Fragments", "C.
    # Imitation" as an alphabetic outline. Missing this let word-level
    # diffing inject [chunk]{.tracked-ins}/.tracked-del} markup across a
    # list-item boundary, which pandoc then mis-parsed into malformed,
    # empty list items in the docx. A short word ("A", "I") followed by
    # ". "/") " at a paragraph's start is genuinely ambiguous with an
    # abbreviated name (e.g. "A. Einstein wrote..."), but treating it as
    # a list marker and falling back to whole-paragraph is the safe
    # direction to be wrong in -- the alternative is corruption.
    if re.match(r"^[A-Za-z]{1,3}[.)]\s", stripped):
        return False
    if FOOTNOTE_DEF_RE.match(stripped):
        return False
    return True


def is_footnote_definition(paragraph: str) -> bool:
    return bool(FOOTNOTE_DEF_RE.match(paragraph.lstrip()))


def wrap_del(p: str) -> str | None:
    """Whole-paragraph delete, as a fenced div -- except a footnote
    definition (`[^N]: ...`), which is dropped entirely instead of
    wrapped. Confirmed against a real chapter: pandoc's footnote-
    definition parser requires the `[^N]: ...` line to be a top-level
    block, not nested inside a fenced div -- nested, the div's own `:::`
    fence isn't recognized either, and both leak into the docx as
    literal text (an empty paragraph plus visible ':::  {.tracked-del}'
    text) instead of becoming a real footnote or a real tracked
    deletion. There's no way to natively track-change a footnote's
    removal this way, so the safe move is to just not emit it -- a
    footnote definition that's gone in the current text is (almost
    always) one whose [^N] reference is gone too, so silently dropping
    it matches what the reader would see anyway. Returns None to mean
    "emit nothing" (the caller filters that out)."""
    if is_footnote_definition(p):
        return None
    return f"::: {{.tracked-del}}\n{p}\n:::"


def wrap_ins(p: str) -> str:
    """Whole-paragraph insert, as a fenced div -- except a footnote
    definition, which is emitted unwrapped so it registers as a real
    footnote (untracked, but correct and visible) instead of leaking
    fence syntax as literal text -- see wrap_del()."""
    if is_footnote_definition(p):
        return p
    return f"::: {{.tracked-ins}}\n{p}\n:::"


def balanced(text: str) -> bool:
    for marker in ("**", "*", "_", "`"):
        if text.count(marker) % 2 != 0:
            return False
    return True


def word_tokenize(text: str) -> list[str]:
    # Keeps whitespace runs as their own tokens so exact spacing survives,
    # and keeps markdown emphasis/comment/citation syntax (see TOKEN_RE)
    # as single atomic tokens, so a word-level diff can never land a
    # tracked-ins/tracked-del boundary in the middle of one.
    return TOKEN_RE.findall(text)


def word_level_diff(old: str, new: str) -> str | None:
    """Returns marked-up text with inline tracked-ins/tracked-del spans,
    or None if the result would have unbalanced markdown markers (caller
    should fall back to whole-paragraph delete+insert in that case)."""
    import difflib

    old_tokens = word_tokenize(old)
    new_tokens = word_tokenize(new)
    sm = difflib.SequenceMatcher(None, old_tokens, new_tokens, autojunk=False)

    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out.append("".join(old_tokens[i1:i2]))
        elif tag == "delete":
            chunk = "".join(old_tokens[i1:i2])
            if chunk.strip():
                out.append(f"[{chunk}]{{.tracked-del}}")
            else:
                out.append(chunk)
        elif tag == "insert":
            chunk = "".join(new_tokens[j1:j2])
            if chunk.strip():
                out.append(f"[{chunk}]{{.tracked-ins}}")
            else:
                out.append(chunk)
        elif tag == "replace":
            del_chunk = "".join(old_tokens[i1:i2])
            ins_chunk = "".join(new_tokens[j1:j2])
            if del_chunk.strip():
                out.append(f"[{del_chunk}]{{.tracked-del}}")
            if ins_chunk.strip():
                out.append(f"[{ins_chunk}]{{.tracked-ins}}")

    result = "".join(out)
    if not balanced(result):
        return None
    return result


# Minimum difflib.SequenceMatcher ratio for two paragraphs within a
# multi-paragraph replace span to be treated as "the same paragraph,
# edited" (and word-level diffed) rather than an unrelated delete +
# insert pair. Fairly permissive: within a replace span, both sides
# already come from the same neighbourhood of the document, so a
# heavily-rewritten paragraph is still usually the better read than
# treating it as wholesale removal + unrelated addition.
PAIR_THRESHOLD = 0.35


def pair_paragraphs(
    old_block: list[str], new_block: list[str], threshold: float = PAIR_THRESHOLD
) -> tuple[list[tuple[int, int]], list[int], list[int]]:
    """Greedily match old_block[i] <-> new_block[j] pairs by textual
    similarity (highest ratio first, one match per paragraph on either
    side). Returns (pairs, unpaired_old_indices, unpaired_new_indices);
    pairs is sorted by old index."""
    import difflib

    candidates = []
    for i, old_p in enumerate(old_block):
        for j, new_p in enumerate(new_block):
            ratio = difflib.SequenceMatcher(None, old_p, new_p, autojunk=False).ratio()
            if ratio >= threshold:
                candidates.append((ratio, i, j))
    candidates.sort(key=lambda c: -c[0])

    used_old: set[int] = set()
    used_new: set[int] = set()
    pairs: list[tuple[int, int]] = []
    for _, i, j in candidates:
        if i in used_old or j in used_new:
            continue
        used_old.add(i)
        used_new.add(j)
        pairs.append((i, j))
    pairs.sort(key=lambda p: p[0])

    unpaired_old = [i for i in range(len(old_block)) if i not in used_old]
    unpaired_new = [j for j in range(len(new_block)) if j not in used_new]
    return pairs, unpaired_old, unpaired_new


def emit_pair(old_p: str, new_p: str, out_paragraphs: list[str]) -> None:
    """Emit one matched old/new paragraph pair: word-level diff if both
    sides are plain prose and the diff comes out balanced, else a plain
    whole-paragraph delete+insert."""
    marked = None
    if is_plain_prose(old_p) and is_plain_prose(new_p):
        marked = word_level_diff(old_p, new_p)
    if marked is not None:
        out_paragraphs.append(marked)
    else:
        deleted = wrap_del(old_p)
        if deleted is not None:
            out_paragraphs.append(deleted)
        out_paragraphs.append(wrap_ins(new_p))


def build_tracked_body(baseline_body: str, current_body: str) -> str:
    import difflib

    baseline_paras = split_paragraphs(baseline_body)
    current_paras = split_paragraphs(current_body)
    sm = difflib.SequenceMatcher(None, baseline_paras, current_paras, autojunk=False)

    out_paragraphs = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            out_paragraphs.extend(current_paras[j1:j2])
        elif tag == "delete":
            for p in baseline_paras[i1:i2]:
                deleted = wrap_del(p)
                if deleted is not None:
                    out_paragraphs.append(deleted)
        elif tag == "insert":
            for p in current_paras[j1:j2]:
                out_paragraphs.append(wrap_ins(p))
        elif tag == "replace":
            old_block = baseline_paras[i1:i2]
            new_block = current_paras[j1:j2]

            if len(old_block) == 1 and len(new_block) == 1:
                emit_pair(old_block[0], new_block[0], out_paragraphs)
                continue

            # Multi-paragraph replace span: try to re-match individual
            # old/new paragraphs within it by similarity before giving up
            # on word-level diffing for the whole span (see module
            # docstring). Emitted in old-paragraph order, splicing in any
            # unpaired new paragraphs at the point (by new-index order)
            # they fall between paired ones, so the output still reads
            # top-to-bottom in roughly document order.
            pairs, unpaired_old, unpaired_new = pair_paragraphs(old_block, new_block)
            old_to_new = dict(pairs)
            unpaired_new_set = set(unpaired_new)
            emitted_new: set[int] = set()
            new_cursor = 0

            for oi in range(len(old_block)):
                if oi in old_to_new:
                    nj = old_to_new[oi]
                    while new_cursor < nj:
                        if new_cursor in unpaired_new_set and new_cursor not in emitted_new:
                            out_paragraphs.append(wrap_ins(new_block[new_cursor]))
                            emitted_new.add(new_cursor)
                        new_cursor += 1
                    emit_pair(old_block[oi], new_block[nj], out_paragraphs)
                    emitted_new.add(nj)
                    new_cursor = max(new_cursor, nj + 1)
                else:
                    deleted = wrap_del(old_block[oi])
                    if deleted is not None:
                        out_paragraphs.append(deleted)

            for nj in range(len(new_block)):
                if nj not in emitted_new:
                    out_paragraphs.append(wrap_ins(new_block[nj]))
                    emitted_new.add(nj)

    return "\n\n".join(out_paragraphs) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True)
    args = ap.parse_args()

    chapter_path = _chapter_path(args.id)
    baseline_path = BASELINES / f"{args.id}.md"

    if not chapter_path.exists():
        raise SystemExit(f"no such chapter: {chapter_path}")
    if not baseline_path.exists():
        raise SystemExit(
            f"no baseline snapshot for {args.id} ({baseline_path} doesn't exist).\n"
            f"Run `make {make_target('baseline', args.id)}` to set one from the current text, "
            f"or re-run `make ingest` if this chapter hasn't been ingested yet."
        )

    current_text = chapter_path.read_text(encoding="utf-8")
    baseline_text = baseline_path.read_text(encoding="utf-8")

    current_frontmatter, current_body = split_frontmatter(current_text)
    _, baseline_body = split_frontmatter(baseline_text)

    current_body = strip_internal_only(current_body, keep_author=True)
    baseline_body = strip_internal_only(baseline_body)
    current_body, author_blocks = take_author_blocks(current_body)

    tracked_body = build_tracked_body(baseline_body, current_body)
    tracked_body = restore_author_blocks(tracked_body, author_blocks)

    out_dir = ROOT / "build" / "_tracked"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{args.id}.md"
    out_path.write_text(current_frontmatter + "\n" + tracked_body, encoding="utf-8")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
