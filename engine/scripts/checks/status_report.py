#!/usr/bin/env python3
"""
One report on where every chapter stands: workflow status, authors, length against the target, open items
(review comments, highlights, TODO marks, citations the linker could not resolve), whether the file differs from
its baseline, the latest snapshot sent out, and who last changed it in git. Read-only.

    python3 scripts/checks/status_report.py            # a table
    python3 scripts/checks/status_report.py --json     # the same, machine-readable (the app's dashboard reads this)

Lengths are counted on the markdown itself, without pandoc: `words` = the running text (editorial comments,
citation keys, footnotes and the bibliography left out), `words_notes` = the footnotes (also those defined after the
bibliography), `words_bib` = what is typed under the bibliography heading, and `words_total` = the text and its notes
(the figure the volume's target range is meant for: notes included, bibliography excluded).
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import json
import re
import subprocess
from collections import Counter

import toc as tocmod
import chapter_meta

from project import ROOT, CHAPTERS, SENT

COMMENT = re.compile(r"<!--.*?-->", re.S)
FN_DEF_START = re.compile(r"^\[\^[^\]\s]+\]:")
BIB_HEAD = re.compile(r"^#{1,6}\s*(bibliography|references|works cited|primary sources|secondary literature)\b", re.I | re.M)
CITE = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")
TODO = re.compile(r"\bTODO\b|\bTBD\b|\bFIXME\b|\bXXX\b|\[\?\]")
WORD = re.compile(r"\w+(?:['’]\w+)*", re.U)


def split_text(md: str) -> tuple[str, list[str], str]:
    """(running text, footnote texts, what is typed from the bibliography heading on) of a chapter file, without
    frontmatter or comments. The notes are taken out first: many chapters define them after the bibliography."""
    raw, end = chapter_meta.split_frontmatter(md)
    body = md[end:] if raw is not None else md
    body = COMMENT.sub("", body)
    text_lines, notes, cur = [], [], None             # cur: the footnote being read (its definition may continue indented)
    for ln in body.split("\n"):
        if FN_DEF_START.match(ln):
            cur = [FN_DEF_START.sub("", ln)]
            notes.append(cur)
        elif cur is not None and (not ln.strip() or ln.startswith(("    ", "\t"))):
            cur.append(ln)
        else:
            cur = None
            text_lines.append(ln)
    text = "\n".join(text_lines)
    m = BIB_HEAD.search(text)
    cut = m.start() if m else len(text)
    return text[:cut], ["\n".join(n) for n in notes], text[cut:]


def words(s: str) -> int:
    s = CITE.sub(" ", s)
    s = re.sub(r"\[\^[^\]]+\]|!\[[^\]]*\]\([^)]*\)|\{[#.][^}]*\}|^#+\s*|^:::.*$|^>\s?", " ", s, flags=re.M)
    s = re.sub(r"\(https?://[^)]*\)|https?://\S+", " ", s)
    return len(WORD.findall(s))


def git_last(rel: str) -> dict | None:
    try:
        r = subprocess.run(["git", "log", "-1", "--format=%an%x1f%aI%x1f%ar", "--", rel], cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return None
    if r.returncode or not r.stdout.strip():
        return None
    who, iso, rel_time = r.stdout.strip().split("\x1f")
    return {"by": who, "when": iso, "ago": rel_time}


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def report() -> dict:
    volume, entries = tocmod.load()
    lo, hi = (volume.get("word_target_per_chapter") or [None, None])[:2]
    rows = []
    for e in entries:
        path = e.path
        row = {"id": e.id, "number": e.number, "part": e.part, "kind": e.kind, "short_title": e.short_title}
        if not path.exists():
            rows.append({**row, "status": "missing", "title": e.seed.get("title"), "authors": [str(a) for a in e.seed.get("authors", [])]})
            continue
        md = path.read_text(encoding="utf-8")
        meta, problem, _ = chapter_meta.read_frontmatter(md)
        meta = meta or {}
        text, notes, typed = split_text(md)
        wt, wn = words(text), sum(words(n) for n in notes)
        raw_comments = COMMENT.findall(md)
        top = " ".join(c for c in raw_comments if "REVIEW at top" in c)
        m = re.search(r"(\d+) citation\(s\) could not be linked", top)
        base = CHAPTERS / ".baselines" / f"{e.id}.md"
        snaps = sorted((SENT / e.id).glob("*.md")) if (SENT / e.id).exists() else []
        sent_when = None
        if snaps:
            p = snaps[-1].stem.split("-")
            if p[0].isdigit() and len(p[0]) == 8:
                sent_when = f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:8]}"
        total = wt + wn
        length = None
        if e.kind == "chapter" and lo and hi:
            length = "under" if total < lo else "over" if total > hi else "within"
        rows.append({
            **row,
            "title": str(meta.get("title") or "").strip() or None,
            "subtitle": str(meta.get("subtitle") or "").strip() or None,
            "authors": chapter_meta.authors_of(meta),
            "status": str(meta.get("status") or "").strip() or None,
            "words": wt, "words_notes": wn, "words_total": total, "words_bib": words(typed), "length": length,
            "review_comments": sum(1 for c in raw_comments if c.lstrip("<!-").lstrip().startswith("REVIEW")),
            "highlights": len([m for m in re.findall(r"==(?=\S)((?:(?!\n[ \t]*\n)[^=])+?)(?<=\S)==", re.sub(r"(?m)^[ \t]*\+[-=:+]*\+[ \t]*$", "", COMMENT.sub("", md))) if not re.fullmatch(r"[+:\-=|\s]*", m)]),
            "todos": len(TODO.findall(COMMENT.sub("", md))),
            "unlinked_citations": int(m.group(1)) if m else 0,
            "has_abstract": bool(meta.get("abstract")),
            "has_acknowledgments": bool(meta.get("acknowledgments") or meta.get("acknowledgements")),
            "baseline": base.exists(),
            "changed_since_baseline": (norm(base.read_text(encoding="utf-8")) != norm(md)) if base.exists() else None,
            "last_sent": sent_when,
            "snapshots": len(snaps),
            "last_change": git_last(str(path.relative_to(ROOT))),
            "frontmatter_problem": problem if problem == "bad-yaml" else None,
        })
    counts = Counter(r.get("status") or "none" for r in rows)
    return {
        "volume": {"name": volume.get("title"), "subtitle": volume.get("subtitle"), "editors": volume.get("editors"),
                   "target": [lo, hi]},
        "chapters": rows,
        "summary": {"statuses": dict(counts), "words_total": sum(r.get("words_total", 0) for r in rows),
                    "open_items": sum(r.get("review_comments", 0) + r.get("highlights", 0) + r.get("todos", 0) + r.get("unlinked_citations", 0) for r in rows)},
    }


def render_text(rep: dict) -> str:
    L = [f"{rep['volume']['name']} --- {rep['summary']['words_total']:,} words in all, {rep['summary']['open_items']} open items", ""]
    L.append(f"{'':>3} {'chapter':36} {'status':21} {'words':>7} {'len':6} {'cmts':>4} {'hl':>3} {'todo':>4} {'unlk':>4}  changed")
    for r in rep["chapters"]:
        if r.get("status") == "missing":
            L.append(f"{'':>3} {r['id']:36} {'(no file yet)':21}")
            continue
        n = f"{r['number']:>2}." if r["number"] else "   "
        ch = {None: "", True: "yes", False: "no"}[r["changed_since_baseline"]]
        L.append(f"{n} {r['id']:36} {r['status'] or '-':21} {r['words_total']:>7,} {r['length'] or '':6} "
                 f"{r['review_comments']:>4} {r['highlights']:>3} {r['todos']:>4} {r['unlinked_citations']:>4}  {ch}")
    L += ["", "status: " + ", ".join(f"{k} {v}" for k, v in sorted(rep["summary"]["statuses"].items()))]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rep = report()
    print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else render_text(rep))


if __name__ == "__main__":
    main()
