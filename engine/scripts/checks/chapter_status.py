#!/usr/bin/env python3
"""
List the chapters grouped by their `status:` frontmatter field, in workflow order.

    python3 scripts/checks/chapter_status.py                          # every status, grouped
    python3 scripts/checks/chapter_status.py --status author-review   # only these (comma/space separated, several allowed)
    python3 scripts/checks/chapter_status.py --flat                   # one list in volume order, with the status per chapter

Final length incl. compiled bibliographies and stub estimates:  --words  (make status WORDS=1 | WORDS=only)
Via make:  make status   |   make status STATUS=author-review   |   make status STATUS="stub in-progress"   |   make status FLAT=1

Statuses (workflow order): stub, ingested, in-progress, editor-review-needed, author-review, editor-final, done.
Chapters with no (or an unrecognised) status are listed last. Word counts are of the chapter text with HTML
comments (REVIEW blocks etc.) left out; footnotes are included.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chapter_meta as cm

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS, chapter_files


def _order() -> list[str]:
    """Chapter ids in volume order (_toc.yaml), else by file name."""
    try:
        import toc as tocmod
        _, entries = tocmod.load()
        return [e.id for e in entries]
    except Exception:
        return []


def words_of(text: str, body_start: int) -> int:
    body = re.sub(r"<!--.*?-->", " ", text[body_start:], flags=re.S)
    return len(re.findall(r"\S+", body))


def collect():
    rows, problems = [], set()
    toc_order = _order()
    files = {p.stem: p for p in chapter_files("[0-9]*.md") if not p.name.startswith("_")
             and not p.stem.endswith(("_reviewed", "-test"))}
    ids = [i for i in toc_order if i in files] + sorted(i for i in files if i not in toc_order)
    for cid in ids:
        text = files[cid].read_text(encoding="utf-8")
        meta, problem, msg = cm.read_frontmatter(text)
        if problem:
            problems.add(msg)
        meta = meta or {}
        _, start = cm.split_frontmatter(text)
        names = cm.authors_of(meta)
        sur = [n.split()[-1] for n in names]
        rows.append({
            "id": cid,
            "status": str(meta.get("status") or "").strip(),
            "title": str(meta.get("title") or "").strip(),
            "authors": ", ".join(sur[:3]) + (" et al." if len(sur) > 3 else ""),
            "words": words_of(text, start),
            "unlisted": bool(toc_order) and cid not in toc_order,
        })
    return rows, problems


def fmt(r, with_status=False) -> str:
    t = r["title"].replace("*", "")
    title = t if len(t) <= 48 else t[:47] + "…"
    extra = "  (not in _toc.yaml)" if r["unlisted"] else ""
    st = f"  [{r['status'] or 'no status'}]" if with_status else ""
    return f"  {r['id']:<40} {r['authors']:<28} {title:<48} {r['words']:>6,} w{st}{extra}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", default="", help="only these statuses (comma or space separated)")
    ap.add_argument("--words", nargs="?", const="1", default="",
                    help="also print the estimated FINAL length (text + notes + compiled bibliographies, with estimates "
                    "for stubs); `--words only` prints just that (scripts/checks/final_wordcount.py)")
    ap.add_argument("--flat", action="store_true", help="one list in volume order, status shown per chapter")
    a = ap.parse_args()
    if a.words.lower() == "only":
        import final_wordcount
        print(final_wordcount.report())
        return 0
    want = [s for s in re.split(r"[,\s]+", a.status.strip().lower()) if s]
    for s in want:
        if s not in cm.statuses(ROOT) + cm.STATUSES:
            print(f"unknown status {s!r}; known: {', '.join(cm.statuses(ROOT))}", file=sys.stderr)
            return 2
    rows, problems = collect()
    for p in sorted(problems):
        print(f"note: {p}", file=sys.stderr)

    if a.flat:
        sel = [r for r in rows if not want or r["status"] in want]
        print(f"{len(sel)} chapter(s), {sum(r['words'] for r in sel):,} words" + (f"  (all chapters: {sum(r['words'] for r in rows):,})" if want else "") + "\n")
        for r in sel:
            print(fmt(r, with_status=True))
        return 0

    known = list(dict.fromkeys(cm.statuses(ROOT) + cm.STATUSES))
    groups = {s: [r for r in rows if r["status"] == s] for s in known}
    other = [r for r in rows if r["status"] not in known]
    shown = 0
    out = []
    for s in known:
        if want and s not in want:
            continue
        if not groups[s] and want == []:
            continue
        out.append(f"{s} ({len(groups[s])} chapters, {sum(r['words'] for r in groups[s]):,} w)" if groups[s] else f"{s} (0)")
        out += [fmt(r) for r in groups[s]] or ["  --"]
        out.append("")
        shown += len(groups[s])
    if other and (not want):
        out.append(f"no / unrecognised status ({len(other)} chapters, {sum(r['words'] for r in other):,} w)")
        for r in other:
            out.append(fmt(r) + (f"  [{r['status']}]" if r["status"] else ""))
        out.append("")
        shown += len(other)
    summary = "  ".join(f"{s}: {len(groups[s])}" for s in known if groups[s])
    total = sum(r["words"] for r in rows)
    print(f"{len(rows)} chapters  --  {summary}" + (f"  no status: {len(other)}" if other else ""))
    print(f"total: {total:,} words" + (f"  (shown below: {sum(r['words'] for g in ([groups[x] for x in known if not want or x in want] + ([other] if not want else [])) for r in g):,})" if want else "") + "\n")
    print("\n".join(out).rstrip())
    if a.words:
        import final_wordcount
        print("\n" + final_wordcount.report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
