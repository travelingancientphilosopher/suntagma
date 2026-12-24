#!/usr/bin/env python3
"""
Three-way import of a returned .docx whose tracked changes are the whole
difference between the version you SENT and the version the author RETURNED
-- typically a Word Compare file (`make chapter-docx-word-compare`, or the
author's own tracked changes) -- into a chapter whose markdown has moved on
since it was sent (footnotes moved under their paragraphs, `[@keys]`,
front matter, REVIEW blocks, your own edits).

    python3 scripts/roundtrip/import_merge.py \\
        --docx "path/to/[Hale] ... compared.docx" \\
        --md chapters/18-hale-20th-century.md \\
        --own-revisions "Mara Ellison"

Writes chapters/18-hale-20th-century_reviewed.md (--out to change); never
touches the chapter itself.

How it works
  base   = the docx with every reviewer revision REJECTED (= what you sent)
  theirs = the docx with every revision ACCEPTED           (= what came back)
  ours   = the current chapter markdown
Revisions by --own-revisions authors (and the pipeline's own stamp) count as
accepted in BOTH base and theirs, since they are already in the chapter.

All three are put into the same shape -- one sentence per line, footnote
text placed inline right after the paragraph that cites it, footnote labels
dropped -- so footnote numbering and position can't cause false clashes, and
`git merge-file` then does the three-way merge: whatever the author changed
and you didn't touch comes through; whatever you changed and the author left
alone stays; and where both changed the same sentence you get a git-style
conflict block

    <<<<<<< current chapter
    ...
    =======
    ...
    >>>>>>> Hale's revision

to resolve by hand (Sublime Merge, or any editor). Footnotes are then
renumbered in order and laid back out under their paragraphs. Your REVIEW blocks and TODO comments are taken out before the merge and put back after the
paragraph they followed. Comments in the docx are not imported unless you pass --comments.

Not merged automatically: YAML front matter (title, abstract, acknowledgments
sit there in the chapter but in the body of the docx). Changes the author made
to those pieces appear as a conflict near the top, or are listed in the
report -- copy them over by hand.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import os
import re
import subprocess
import sys
import shutil
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_comments as ec  # noqa: E402
from ingest_docx import highlight_spans_to_md, merge_adjacent_emphasis  # noqa: E402
from sentence_textconv import split_sentences  # noqa: E402

CONT = "⁂"        # ⁂  continuation sentence of the same physical line
N_START = "‹fn›"     # ‹fn›  a footnote begins
N_LINE = "‹ln›"      # ‹ln›  a new physical line inside a footnote
N_PARA = "‹¶›"  # ‹¶›   a new paragraph inside a footnote
REF = "[^]"

_REF_RE = re.compile(r"\[\^([^\]\s]+)\](?!:)")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_NOSPLIT = re.compile(r"\s*(#|\||:::|!\[|<|[-*_]{3,}\s*$)")


def convert_docx(docx: Path, mode: str) -> str:
    """docx -> markdown with every revision accepted / rejected, normalised
    exactly as a first ingest (and import_review.py) does."""
    raw = subprocess.run(
        ["pandoc", str(docx), f"--track-changes={mode}", "--wrap=none", "-t", "markdown+smart"],
        capture_output=True, text=True, check=True).stdout
    raw = unicodedata.normalize("NFC", raw)
    raw = merge_adjacent_emphasis(raw)
    return highlight_spans_to_md(raw)


# ---------------------------------------------------------------------------
# markdown <-> merge shape
# ---------------------------------------------------------------------------

def _split_line(line: str) -> list[str]:
    if _NOSPLIT.match(line) or not line.strip():
        return [line]
    return split_sentences(line)


def _sentence_lines(text: str, first_prefix: str = "") -> list[str]:
    """Physical lines of `text` -> one sentence per line; continuation
    sentences carry the CONT marker so the line can be rebuilt."""
    out: list[str] = []
    for i, phys in enumerate(text.split("\n")):
        parts = _split_line(phys)
        for j, p in enumerate(parts):
            if j == 0:
                out.append((first_prefix if i == 0 else "") + p)
            else:
                out.append(CONT + p)
    return out


def _note_lines(def_text: str) -> list[str]:
    body = ec._FOOTDEF_RE.sub("", def_text, count=1)
    body = _REF_RE.sub(REF, body)
    out: list[str] = []
    paras = re.split(r"\n[ \t]*\n", body)
    for pi, para in enumerate(paras):
        para = re.sub(r"(?m)^(?: {4}|\t)", "", para) if pi else para
        for li, phys in enumerate(para.split("\n")):
            marker = N_START if (pi == 0 and li == 0) else (N_PARA if li == 0 else N_LINE)
            parts = _split_line(phys) if phys.strip() else [phys]
            for j, p in enumerate(parts):
                out.append((marker + " " if j == 0 else CONT) + p)
    return out


def anchor_norm(text: str) -> str:
    t = re.sub(r"\[\^[^\]]*\]|\[@[^\]]*\]|<!--.*?-->|[*_=\\\[\]>#]", "", text, flags=re.S)
    return re.sub(r"\s+", " ", t).strip().lower()[:300]


def reinsert_comments(body: str, comments: list[tuple[str | None, str]], report: list[str]) -> str:
    """Put the chapter's own HTML comment blocks (REVIEW notes, TODOs) back after the
    paragraph they followed. They are taken out before the merge because a comment next
    to a changed sentence would otherwise be a needless conflict."""
    import difflib
    chunks = body.split("\n\n")
    units: list[list[str]] = []           # [paragraph chunk(s) + notes]
    i = 0
    while i < len(chunks):
        c = chunks[i]
        if c.startswith("<<<<<<<"):
            u = [c]
            while not chunks[i].rstrip().endswith(">>>>>>> author's revision") and i + 1 < len(chunks):
                i += 1; u.append(chunks[i])
            units.append(u)
        elif re.match(r"\[\^[^\]]+\]:", c) and units:
            units[-1].append(c)
        else:
            units.append([c])
        i += 1
    keys = []
    for u in units:
        first = u[0]
        if first.startswith("<<<<<<<"):
            first = first.split("\n", 1)[1] if "\n" in first else (u[1] if len(u) > 1 else "")
        keys.append(anchor_norm(first))
    after: dict[int, list[str]] = {}
    cursor = -1
    for anchor, html in comments:
        if anchor is None:
            idx = -1
        else:
            best, idx = 0.0, None
            for k in range(max(cursor, 0), len(units)):
                r = difflib.SequenceMatcher(None, anchor[:200], keys[k][:200], autojunk=False).ratio()
                if r > best + 1e-9:
                    best, idx = r, k
                    if r > 0.97:
                        break
            if idx is None or best < 0.45:
                report.append(f"couldn't re-place a comment block (after: {anchor[:50]!r}); put at the end")
                idx = len(units) - 1
        cursor = max(cursor, idx)
        after.setdefault(idx, []).append(html)
    out: list[str] = []
    out.extend(after.get(-1, []))
    for k, u in enumerate(units):
        out.extend(u)
        out.extend(after.get(k, []))
    return "\n\n".join(out)


_BIB_HEAD = re.compile(
    r"^(?:#+\s*)?[\[*_]*\s*(?:bibliography|works cited|references|literature cited|bibliography and works cited"
    r"|primary and secondary (?:sources|literature)|secondary literature)\s*[\]*_]*(?:\{[^}]*\})?\s*$", re.I)


def split_bibliography(blocks: list) -> int:
    """Index of the block that starts the bibliography (or len(blocks))."""
    for i, b in enumerate(blocks):
        if b.kind == "para" and "\n" not in b.text.strip() and _BIB_HEAD.match(b.text.strip()):
            return i
    return len(blocks)


def linearize(md_text: str, with_tail: bool = False, strip_html: bool = False):
    """-> (lines, frontmatter[, bibliography tail text]). Blocks are separated by one
    blank line; each paragraph is followed directly by the notes it cites.
    The bibliography section is left out (it is never merged)."""
    blocks = ec.parse_blocks(md_text)
    front = ""
    if blocks and blocks[0].kind == "front":
        front = blocks[0].text + blocks[0].sep
        blocks = blocks[1:]
    cut = split_bibliography(blocks)
    tail = "".join(b.text + (b.sep or "\n\n") for b in blocks[cut:] if b.kind != "def")
    all_defs = [b for b in blocks if b.kind == "def"]       # notes may sit after the bibliography
    blocks = blocks[:cut]
    defs: dict[str, str] = {}
    for b in all_defs:
        if b.key and b.key not in defs:
            defs[b.key] = b.text
    used: set[str] = set()
    lines: list[str] = []

    def emit_notes(text: str) -> None:
        for key in _REF_RE.findall(_COMMENT_RE.sub("", text)):
            if key in defs and key not in used:
                used.add(key)
                lines.extend(_note_lines(defs[key]))
                emit_notes(defs[key])          # a note citing another note

    comments: list[tuple[str | None, str]] = []
    prev_anchor: str | None = None
    for b in blocks:
        if b.kind == "def":
            continue
        if b.kind == "html" and strip_html:
            comments.append((prev_anchor, b.text))
            continue
        if b.kind != "html":
            prev_anchor = anchor_norm(b.text)
        if lines:
            lines.append("")
        text = b.text if b.kind == "html" else _REF_RE.sub(REF, b.text)
        if b.kind == "html":
            lines.extend(text.split("\n"))
        else:
            lines.extend(_sentence_lines(text))
            emit_notes(b.text)
    for key, d in defs.items():                # notes nobody cites: keep, at the end
        if key not in used:
            lines.append("")
            lines.extend(_note_lines(d))
    if strip_html:
        return lines, front, tail, comments
    return (lines, front, tail) if with_tail else (lines, front)


def _rebuild_group(lines: list[str], counter: list[int], report: list[str]) -> str:
    """lines: one blank-line-free group (a paragraph and its notes) -> markdown."""
    body: list[list[str]] = []                 # physical lines, each a list of sentences
    notes: list[list[list[list[str]]]] = []    # note -> paragraph -> physical line -> sentences
    in_note = False
    for ln in lines:
        if ln.startswith(N_START):
            notes.append([[[ln[len(N_START):].lstrip(" ")]]]); in_note = True
        elif ln.startswith(N_PARA) and notes:
            notes[-1].append([[ln[len(N_PARA):].lstrip(" ")]])
        elif ln.startswith(N_LINE) and notes:
            notes[-1][-1].append([ln[len(N_LINE):].lstrip(" ")])
        elif ln.startswith(CONT):
            if in_note and notes:
                notes[-1][-1][-1].append(ln[len(CONT):])
            elif body:
                body[-1].append(ln[len(CONT):])
            else:
                body.append([ln[len(CONT):]])
        else:
            body.append([ln]); in_note = False
    para = "\n".join(" ".join(p) for p in body)
    n_refs = para.count(REF)
    if n_refs != len(notes):
        report.append(f"{n_refs} footnote reference(s) but {len(notes)} note text(s) near: {para[:70]!r}")
    labels = []
    for _ in range(max(n_refs, len(notes))):
        counter[0] += 1
        labels.append(counter[0])
    it = iter(labels)
    para = re.sub(re.escape(REF), lambda m: f"[^{next(it, '?')}]", para)
    out_notes = []
    for lab, note in zip(labels, notes):
        paras = []
        for pi, plines in enumerate(note):
            text = "\n".join(" ".join(pl) for pl in plines)
            paras.append(re.sub(r"(?m)^", "    ", text) if pi else text)
        out_notes.append(f"[^{lab}]: " + "\n\n".join(paras))
    chunks = ([para] if para.strip() or not out_notes else []) + out_notes
    return "\n\n".join(chunks)


_OPEN = re.compile(r"^<<<<<<<(?: .*)?$")
_MID = re.compile(r"^=======$")
_CLOSE = re.compile(r"^>>>>>>>(?: .*)?$")


def _segments(lines: list[str]):
    """git merge-file output -> [("common", [lines]) | ("conflict", ours, theirs, labels)]"""
    segs, cur, i = [], [], 0
    while i < len(lines):
        if _OPEN.match(lines[i]):
            if cur:
                segs.append(["common", cur]); cur = []
            lab_o = lines[i]; i += 1
            o = []
            while not _MID.match(lines[i]):
                o.append(lines[i]); i += 1
            i += 1
            t = []
            while not _CLOSE.match(lines[i]):
                t.append(lines[i]); i += 1
            segs.append(["conflict", o, t, (lab_o, lines[i])]); i += 1
        else:
            cur.append(lines[i]); i += 1
    if cur:
        segs.append(["common", cur])
    return segs


def group_conflicts(lines: list[str]) -> list[str]:
    """Widen every conflict to whole paragraph-plus-notes groups (so a side is
    always complete, with its footnotes), merging conflicts that share a group."""
    segs = _segments(lines)
    out: list[list] = []          # items: ["common", lines] | ["conflict", o, t, labels]
    i = 0
    while i < len(segs):
        seg = segs[i]
        if seg[0] == "common":
            out.append(["common", list(seg[1])]); i += 1
            continue
        # prefix: the tail of the previous common block back to its last blank line
        o, t, labels = list(seg[1]), list(seg[2]), seg[3]
        if out and out[-1][0] == "common":
            prev = out[-1][1]
            k = len(prev)
            while k > 0 and prev[k - 1] != "":
                k -= 1
            pre = prev[k:]
            del prev[k:]
            o, t = pre + o, pre + t
        i += 1
        while True:
            nxt = segs[i] if i < len(segs) else None
            if nxt is None:
                break
            if nxt[0] == "common":
                c = nxt[1]
                k = 0
                while k < len(c) and c[k] != "":
                    k += 1
                o, t = o + c[:k], t + c[:k]
                rest = c[k:]
                if rest:                       # a blank line reached: the group ends here
                    segs[i] = ["common", rest]
                    break
                i += 1                         # all of it belongs to this group; maybe another conflict follows
                continue
            o, t = o + nxt[1], t + nxt[2]       # next conflict in the same group
            i += 1
        out.append(["conflict", o, t, labels])
    res: list[str] = []
    for item in out:
        if item[0] == "common":
            res.extend(item[1])
        else:
            res.extend([item[3][0]] + item[1] + ["======="] + item[2] + [item[3][1]])
    return res


def rebuild(lines: list[str], start: int, report: list[str]) -> str:
    """merged lines -> markdown; footnotes numbered from `start` in order of appearance."""
    counter = [start - 1]

    def groups(ls: list[str]) -> list[str]:
        out, cur = [], []
        for ln in ls:
            if ln == "":
                if cur:
                    out.append(_rebuild_group(cur, counter, report)); cur = []
            else:
                cur.append(ln)
        if cur:
            out.append(_rebuild_group(cur, counter, report))
        return out

    out: list[str] = []
    for kind, *rest in [(s[0], *s[1:]) for s in _segments(lines)]:
        if kind == "common":
            out.extend(groups(rest[0]))
        else:
            o, t, labels = rest
            out.append(labels[0])
            out.extend(groups(o))
            out.append("=======")
            out.extend(groups(t))
            out.append(labels[1])
    return "\n\n".join(out) + "\n"


# ---------------------------------------------------------------------------

def link_like_ours(md_body: str, front: str, repo: Path, master_bib: Path | None, td: Path, tag: str) -> str:
    """Run the chapter's footnote-citation linking over a docx conversion, in a
    throw-away copy of the repo (so nothing is written to bib/volume.bib), so
    that the author's footnotes read like yours (`[@key, 12]`, not `Zeller 1876, 12`)
    and the three-way merge compares like with like."""
    tree = td / f"tree-{tag}"
    (tree / "chapters").mkdir(parents=True)
    (tree / "bib").mkdir()
    # the scripts this one runs with (the project's own, or the app's engine), and a project.yaml of the throw-away
    # copy, so the linker's --apply writes there and never to the real bibliography (VOLUME_ROOT is set to the project)
    shutil.copytree(Path(__file__).resolve().parents[1], tree / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    (tree / "project.yaml").write_text("chapters: chapters\nbibliography: bib/volume.bib\n", encoding="utf-8")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "common"))
        from project import BIB as vb
    except Exception:
        vb = repo / "bib" / "volume.bib"
    (tree / "bib" / "volume.bib").write_text(vb.read_text(encoding="utf-8") if vb.exists() else "", encoding="utf-8")
    md = tree / "chapters" / "x.md"
    md.write_text(front + "\n" + md_body, encoding="utf-8")
    if master_bib is None:
        master_bib = td / "empty.bib"
        master_bib.write_text("", encoding="utf-8")
    r = subprocess.run(
        [sys.executable, str(tree / "scripts" / "bibliography" / "link_citations.py"), "--md", str(md), "--master-bib", str(master_bib),
         "--parse-unmatched", "--from-footnotes", "--apply"], capture_output=True, text=True,
        env=dict(os.environ, VOLUME_ROOT=str(tree)))
    if r.returncode:
        print(f"warning: linking citations in the {tag} text failed ({r.stderr.strip()[-200:]}); merging unlinked")
        return md_body
    out = md.read_text(encoding="utf-8")
    out = out[len(front):].lstrip("\n") if out.startswith(front) else out
    return re.sub(r"<!--.*?-->[ \t]*\n*", "", out, flags=re.S)       # link-citations' own report blocks


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--docx", required=True, type=Path)
    ap.add_argument("--md", required=True, type=Path, help="the current chapter")
    ap.add_argument("--out", type=Path, help="default: <md-stem>_reviewed.md next to --md")
    ap.add_argument("--own-revisions", action="append", default=[], metavar="AUTHOR",
                    help="revisions by this author are already in the chapter (repeatable)")
    ap.add_argument("--master-bib", type=Path, help="your Zotero export, for linking the author's new citations")
    ap.add_argument("--no-link", action="store_true",
                    help="don't link the author's footnote citations before merging (expect many conflicts)")
    ap.add_argument("--comments", action="store_true",
                    help="also add Word comments from the docx that aren't in the chapter (off by default: in a "
                    "Word-compare file they are the comments you SENT, already in the chapter, often reworded since)")
    args = ap.parse_args()
    out_path = args.out or args.md.with_name(args.md.stem + "_reviewed.md")

    ours_text = args.md.read_text(encoding="utf-8")
    own = list(args.own_revisions) + list(ec.BUILD_REVISION_AUTHORS)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        docx = args.docx
        try:
            docx2, info = ec.accept_revisions_by(docx, own, td)
            if docx2:
                docx = docx2
        except Exception as e:           # noqa: BLE001
            print(f"warning: couldn't pre-accept own revisions ({e}); treating all as the author's")
        base_md = convert_docx(docx, "reject")
        theirs_md = convert_docx(docx, "accept")

        o_front = ec.parse_blocks(ours_text)
        o_front = (o_front[0].text + o_front[0].sep) if o_front and o_front[0].kind == "front" else ""
        if not args.no_link:
            from project import ROOT as repo
            base_md = link_like_ours(base_md, o_front, repo, args.master_bib, td, "base")
            theirs_md = link_like_ours(theirs_md, o_front, repo, args.master_bib, td, "theirs")
        # a comment-free copy of the chapter's body for merging stays as is: its
        # REVIEW blocks are ours-only lines and merge through untouched.
        o_lines, front, o_tail, o_comments = linearize(ours_text, strip_html=True)
        b_lines, _, b_tail, _ = linearize(base_md, strip_html=True)
        t_lines, _, t_tail, _ = linearize(theirs_md, strip_html=True)
        files = {}
        for name, ls in (("ours", o_lines), ("base", b_lines), ("theirs", t_lines)):
            p = td / f"{name}.txt"
            p.write_text("\n".join(ls) + "\n", encoding="utf-8")
            files[name] = p
        r = subprocess.run(
            ["git", "merge-file", "-p", "-L", "current chapter", "-L", "version you sent",
             "-L", "author's revision", str(files["ours"]), str(files["base"]), str(files["theirs"])],
            capture_output=True, text=True)
        if r.returncode < 0 or r.returncode > 127 or (r.returncode and not r.stdout):
            sys.exit(f"git merge-file failed: {r.stderr}")
        n_conflicts = r.returncode
        merged_lines = group_conflicts(r.stdout.rstrip("\n").split("\n"))

    labels = [int(k) for k in _REF_RE.findall(ours_text) if k.isdigit()]
    start = min(labels) if labels else 1
    report: list[str] = []
    body = reinsert_comments(rebuild(merged_lines, start, report).rstrip("\n"), o_comments, report) + "\n"
    text = front + body + ("\n" + o_tail if o_tail else "")
    bib_changed = 0
    if b_tail != t_tail:
        norm = lambda x: [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", x) if p.strip()]  # noqa: E731
        bp, tp = norm(b_tail), norm(t_tail)
        bib_changed = len(set(bp) ^ set(tp))

    n_placed = n_unplaced = n_skipped = 0
    if args.comments:
        before = set(re.findall(r"<!--.*?-->", text, re.S))
        text, n_placed, n_unplaced, n_skipped = ec.merge_comments_into_text(args.docx, text, existing_text=ours_text)
        # a comment you already have (e.g. as a REVIEW-AUTHOR block) must not come back as a second copy
        known = re.sub(r"\s+", " ", re.sub(r"[*_\\]", "", ours_text)).lower()
        for blk in set(re.findall(r"<!--.*?-->", text, re.S)) - before:
            msg = blk.split("):", 1)[-1] if "):" in blk else blk
            snip = re.sub(r"\s+", " ", re.sub(r"[*_\\]|-->", "", msg)).strip().lower()[:70]
            if len(snip) > 25 and snip in known:
                text = text.replace(blk + "\n\n", "").replace(blk, "")
                n_placed -= 1
                n_skipped += 1

    out_path.write_text(text, encoding="utf-8")
    print(f"wrote {out_path}")
    print(f"three-way merge: {n_conflicts} conflict(s)"
          + (" -- search the file for '<<<<<<< current chapter'" if n_conflicts else ""))
    if args.comments:
        print(f"comments: {n_placed} placed, {n_unplaced} unplaced, {n_skipped} already in the chapter")
    for w in report:
        print("  warning:", w)
    if bib_changed:
        print(f"The author also changed the bibliography ({bib_changed} entries added, changed or removed); "
              "it is NOT merged -- see the bibliography report from `make import` (UNTRACKED=apply drafts entries).")
    print("Front matter (title, abstract, acknowledgments) is never merged automatically: "
          "check the top of the file for conflicts, and see the abstract.")
    print(f"Review with:  diff {args.md} {out_path}   (then rename over the chapter)")


if __name__ == "__main__":
    main()
