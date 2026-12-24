#!/usr/bin/env python3
"""
Estimate the volume's FINAL length: text + notes + the compiled bibliography of every chapter, plus an
estimate for the chapters that are still stubs.

    python3 scripts/checks/final_wordcount.py            # the report
    make status WORDS=1                           # the same, after the usual status listing
    make status WORDS=only                        # only this report

How the numbers are made
  * Each chapter goes through the same pandoc build as the docx (style/defaults/docx.yaml, comments left
    out, citeproc run), but to pandoc's JSON, so what is counted is the text AS IT WILL PRINT: in-text and
    footnote citations come out as "(Harlow 1953, 53)", not "[@harlow1953]".
  * text + notes   = everything except the bibliography (headings, body, block quotes, footnotes).
  * bibliography   = the entries citeproc compiles from bib/volume.bib (the #refs list, including `nocite`
                     entries). A chapter whose references are still only a TYPED list (not linked yet) is counted
                     from that list instead, marked "typed". If the typed list is clearly longer than the compiled
                     one, the row is flagged: some entries aren't linked yet (`make link-citations`).
  * A chapter with `status: stub` gets an ESTIMATE instead: text from the volume's target range
    (_toc.yaml `word_target_per_chapter`), a shared budget for introduction + afterword
    (`word_target_frontmatter`), and a bibliography in the same proportion to its text as the median written chapter's.
    Override any of it in _toc.yaml:

        volume:
          word_estimates:          # all optional
            chapter: 7250          # text + notes of a stub chapter
            chapter_bibliography: 1000
            afterword: 2500        # likewise introduction:, or any other unnumbered entry's id
            afterword_bibliography: 600
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chapter_meta as cm  # noqa: E402

from project import ROOT  # the volume's folder (scripts/common/project.py)
BIB_HEADINGS = {"bibliography", "references", "works cited", "sources", "primary sources", "secondary sources",
                "select bibliography", "literature", "abbreviations and editions"}


# ---------------------------------------------------------------------------
# pandoc AST -> words
# ---------------------------------------------------------------------------

def _text(x) -> str:
    """All the text of a pandoc AST node (or list of nodes), notes included."""
    if isinstance(x, list):
        return " ".join(_text(i) for i in x)
    if not isinstance(x, dict):
        return ""
    t, c = x.get("t"), x.get("c")
    if t == "Str":
        return c
    if t in ("Space", "SoftBreak", "LineBreak"):
        return " "
    if t in ("Code", "Math", "RawInline", "RawBlock", "CodeBlock"):
        return c[1] if isinstance(c, list) and len(c) > 1 and isinstance(c[1], str) else ""
    if t == "Cite":
        return _text(c[1])
    if t == "Image":
        return ""
    if t in ("Link", "Span", "Div"):
        return _text(c[1])                       # [attr, content(, target)]
    if t == "Header":
        return _text(c[2])
    if t == "Table":
        return _text(c)
    if isinstance(c, list):
        return " ".join(_text(i) for i in c)
    return ""


def words(x) -> int:
    return len(re.findall(r"\S+", _text(x)))


def _header_name(b) -> str:
    return re.sub(r"[:\s]+$", "", _text(b["c"][2]).strip().lower())


# The title block that style/filters/chapter-header.lua puts in front of every chapter (affiliation lines,
# "Chapter N . Part", the abstract) is not the chapter's text: leading blocks of these kinds are not counted.
HEADER_CLASSES = {"affilline", "affillinemid", "chaptermeta", "abstractbox", "provisionalbox"}


def _is_header_block(b) -> bool:
    t = b.get("t")
    if t == "Div":
        return bool(HEADER_CLASSES & set(b["c"][0][1]))
    if t == "RawBlock":
        return any(k in str(b["c"][1]) for k in ("abstractlabel", "titleblock", "provisionalnote"))
    return False


def count_blocks(blocks: list) -> dict:
    text = refs = typed = 0
    in_typed = None
    lead = 0
    while lead < len(blocks) and _is_header_block(blocks[lead]):
        lead += 1
    for b in blocks[lead:]:
        t = b.get("t")
        if t == "Div" and b["c"][0][0].startswith("refs"):          # refs, refs_primary, refs_secondary (keywordbib.lua)
            refs += words(b["c"][1])
            continue
        if t == "Header":
            level = b["c"][0]
            if _header_name(b) in BIB_HEADINGS:
                in_typed = level
                continue
            if in_typed is not None and level <= in_typed:
                in_typed = None
        if in_typed is not None:
            typed += words(b)
        else:
            text += words(b)
    return {"text": text, "refs": refs, "typed": typed}


def build_json(path: Path) -> list:
    r = subprocess.run(
        ["pandoc", str(path), "-d", str(ROOT / "style" / "defaults" / "docx.yaml"),
         "-M", "commentmode=clean", "-t", "json"],
        capture_output=True, text=True, cwd=ROOT)
    if r.returncode:
        raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "pandoc failed")
    missing = len(set(re.findall(r"citation (\S+) not found", r.stderr)))
    return json.loads(r.stdout)["blocks"], missing


def chapter_counts(path: Path) -> dict:
    blocks, missing = build_json(path)
    c = count_blocks(blocks)
    c["missing"] = missing
    return c


# ---------------------------------------------------------------------------
# the volume
# ---------------------------------------------------------------------------

def _kind(entry) -> str:
    n = entry.id.lower()
    if "introduction" in n:
        return "introduction"
    if "afterword" in n:
        return "afterword"
    return "chapter" if entry.number is not None else "frontmatter"


def collect() -> tuple[dict, list[dict]]:
    import toc as tocmod
    volume, entries = tocmod.load()
    rows = []
    for e in entries:
        if not e.path.exists():
            continue
        text = e.path.read_text(encoding="utf-8")
        meta, _, _ = cm.read_frontmatter(text)
        status = str((meta or {}).get("status") or "").strip()
        row = {"id": e.id, "kind": _kind(e), "status": status, "stub": status == "stub"}
        try:
            row.update(chapter_counts(e.path))
        except Exception as ex:                      # noqa: BLE001
            row.update(text=0, refs=0, typed=0, missing=0, error=str(ex)[:80])
        rows.append(row)
    return volume, rows


def _estimates(volume: dict, rows: list[dict]) -> None:
    """Fill row['est_text'] / row['est_bib'] for stubs."""
    cfg = (volume or {}).get("word_estimates") or {}
    lo, hi = (volume or {}).get("word_target_per_chapter") or (6000, 8500)
    front_budget = (volume or {}).get("word_target_frontmatter") or 6000
    written = [r for r in rows if not r["stub"]]

    def bib_of(r):
        return r["refs"] or r["typed"]

    ratios = [bib_of(r) / r["text"] for r in written if bib_of(r) and r["text"]]
    ratio = statistics.median(ratios) if ratios else 0.0       # bibliography words per word of text
    front_written = sum(r["text"] for r in written if r["kind"] != "chapter")
    front_stubs = [r for r in rows if r["stub"] and r["kind"] != "chapter"]
    share = max(front_budget - front_written, 0) // max(len(front_stubs), 1) if front_stubs else 0
    for r in rows:
        if not r["stub"]:
            continue
        key = r["kind"] if r["kind"] != "frontmatter" else r["id"]
        if r["kind"] == "chapter":
            r["est_text"] = int(cfg.get("chapter") or (lo + hi) // 2)
            r["est_range"] = (lo, hi)
            bib_key = "chapter_bibliography"
        else:
            r["est_text"] = int(cfg.get(key) or max(share, 1000))
            bib_key = f"{key}_bibliography"
        r["est_bib"] = int(cfg[bib_key]) if cfg.get(bib_key) is not None else int(round(ratio * r["est_text"]))
    rows_ratio = ratio
    for r in rows:
        r["ratio"] = rows_ratio


def report() -> str:
    volume, rows = collect()
    _estimates(volume, rows)
    target = (volume or {}).get("word_target_total") or 150000
    out = ["ESTIMATED FINAL LENGTH  (text + notes + compiled bibliography, as it will print)", ""]
    w = max((len(r["id"]) for r in rows), default=10)
    out.append(f"  {'':<{w}}  {'text+notes':>10}  {'bibliography':>12}  {'total':>8}")
    notes = []
    tt = tb = 0
    n_written = 0
    for r in rows:
        if r["stub"]:
            continue
        bib = r["refs"] or r["typed"]
        flag = ""
        if not r["refs"] and r["typed"]:
            flag = "  typed"
        elif r["refs"] and r["typed"] > r["refs"] * 1.2:
            flag = f"  typed list longer ({r['typed']:,} w): unlinked entries?"
        if r.get("missing"):
            flag += f"  {r['missing']} cited key(s) not in bib"
        if r.get("error"):
            flag += f"  ERROR: {r['error']}"
        out.append(f"  {r['id']:<{w}}  {r['text']:>10,}  {bib:>12,}  {r['text'] + bib:>8,}{flag}")
        tt += r["text"]
        tb += bib
        n_written += 1
    out.append(f"  {'-' * w}  {'-' * 10}  {'-' * 12}  {'-' * 8}")
    out.append(f"  {f'written ({n_written})':<{w}}  {tt:>10,}  {tb:>12,}  {tt + tb:>8,}")

    stubs = [r for r in rows if r["stub"]]
    et = eb = 0
    if stubs:
        out += ["", "  stubs (estimates):"]
        for r in stubs:
            line = f"  {r['id']:<{w}}  {r['est_text']:>10,}  {r['est_bib']:>12,}  {r['est_text'] + r['est_bib']:>8,}  [{r['kind']}]"
            if "est_range" in r:
                a, b = r["est_range"]
                line += f"  text range {a:,}--{b:,}"
            out.append(line)
            et += r["est_text"]
            eb += r["est_bib"]
        out.append(f"  {'estimated stubs':<{w}}  {et:>10,}  {eb:>12,}  {et + eb:>8,}")
    out += ["", f"  {'PROJECTED FINAL':<{w}}  {tt + et:>10,}  {tb + eb:>12,}  {tt + tb + et + eb:>8,}"
                f"   (volume target: ~{target:,}; text+notes alone: {tt + et:,}; bibliographies alone: {tb + eb:,})"]
    if stubs:
        lo_t = sum(r["est_range"][0] if "est_range" in r else r["est_text"] for r in stubs)
        hi_t = sum(r["est_range"][1] if "est_range" in r else r["est_text"] for r in stubs)
        out.append(f"  {'':<{w}}  range if the stub chapters land at the low/high end of the per-chapter target: "
                   f"{tt + tb + lo_t + eb:,} -- {tt + tb + hi_t + eb:,}")
    out += ["", "  Counts use the docx build (style/defaults/docx.yaml): citations as printed, comments left out.",
            "  Estimates: stub chapter = middle of `word_target_per_chapter`; introduction + afterword share",
            "  `word_target_frontmatter`; a stub's bibliography = the median bibliography/text ratio of the written ones. Override under",
            "  `volume: word_estimates:` in chapters/_toc.yaml."]
    return "\n".join(out)


if __name__ == "__main__":
    print(report())
