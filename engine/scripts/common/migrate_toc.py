#!/usr/bin/env python3
"""
ONE-TIME migration: unify chapters/_toc.yaml with the chapters' own frontmatter.

    python3 scripts/common/migrate_toc.py            # dry run: shows what would change
    python3 scripts/common/migrate_toc.py --apply    # rewrite _toc.yaml and the chapter frontmatter

Before: _toc.yaml listed id, number, part, title, authors, affiliation and status
for every chapter, and each chapter file repeated them. After:
  - _toc.yaml keeps only the volume block and `contents:` (order + parts); chapter
    numbers are derived from the order;
  - each chapter's frontmatter holds one `author:` list of maps (name, affiliation,
    email where known) and `status`; `chapter-number`, `part`, the chapter-wide
    `affiliation` and `correspondence` are removed (number/part are derived at build
    time; correspondence became the author's `email`).
Where the two sources disagreed (status, title, affiliation) the chapter file wins:
it is the one that has been edited since. Every disagreement is printed. A backup of
every touched file is written next to it as <name>.pre-unify.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS
TOC = CHAPTERS / "_toc.yaml"
FM = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
PLAIN = re.compile(r"^[A-Za-zÀ-ÿĀ-ž0-9][A-Za-zÀ-ÿĀ-ž0-9 .,@/_\-]*$")
DROP = {"chapter-number", "part", "affiliation", "correspondence"}


def q(v) -> str:
    s = str(v)
    return s if PLAIN.match(s) and s.lower() not in ("yes", "no", "true", "false", "null") and ": " not in s else json.dumps(s, ensure_ascii=False)


def split_segments(fm: str):
    segs, cur = [], None
    for line in fm.split("\n"):
        m = re.match(r"^([A-Za-z][\w-]*):", line)
        if m:
            cur = [m.group(1), [line]]
            segs.append(cur)
        elif cur is not None:
            cur[1].append(line)
        else:
            segs.append(["", [line]])
    return segs


def author_block(people) -> list[str]:
    lines = ["author:"]
    for p in people:
        lines.append(f"  - name: {q(p['name'])}")
        for k in ("affiliation", "email", "orcid"):
            if p.get(k):
                lines.append(f"    {k}: {q(p[k])}")
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    old = yaml.safe_load(TOC.read_text(encoding="utf-8"))
    if "contents" in old:
        sys.exit("_toc.yaml is already in the new format -- nothing to do")
    entries = old["chapters"]
    print(f"{len(entries)} chapter(s) in the old _toc.yaml\n")

    # first pass: every author's known affiliation, from all chapters
    known: dict[str, str] = {}
    meta_by_id, text_by_id = {}, {}
    for e in entries:
        p = CHAPTERS / f"{e['id']}.md"
        if not p.exists():
            continue
        t = p.read_text(encoding="utf-8")
        m = FM.match(t)
        meta_by_id[e["id"]] = (yaml.safe_load(m.group(1)) or {}) if m else {}
        text_by_id[e["id"]] = t

    def affiliations_for(e):
        """-> list of dicts {name, affiliation, email, orcid} for the chapter."""
        meta = meta_by_id.get(e["id"], {})
        raw = meta.get("author", e.get("authors", []))
        if isinstance(raw, (str, dict)):
            raw = [raw]
        names = [a["name"] if isinstance(a, dict) else str(a) for a in raw]
        chap_aff = meta.get("affiliation") or e.get("affiliation")
        parts = [x.strip() for x in str(chap_aff).split(" / ")] if chap_aff else []
        people = []
        for i, a in enumerate(raw):
            d = dict(a) if isinstance(a, dict) else {"name": str(a)}
            if not d.get("affiliation"):
                if chap_aff and len(names) == 1:
                    d["affiliation"] = str(chap_aff)
                elif chap_aff and len(parts) == len(names) > 1:
                    d["affiliation"] = parts[i]           # "Eastbrook College / Northfield University" for two authors, in order
                elif chap_aff and len(set(parts)) == 1:
                    d["affiliation"] = parts[0]
            people.append(d)
        return people

    plans = {}
    for e in entries:
        people = affiliations_for(e)
        for p in people:
            if p.get("affiliation"):
                known.setdefault(p["name"], p["affiliation"])
        plans[e["id"]] = people
    for cid, people in plans.items():           # fill gaps from the same person's other chapters
        for p in people:
            if not p.get("affiliation") and p["name"] in known:
                p["affiliation"] = known[p["name"]]
                p["_filled"] = True

    notes = []
    for e in entries:
        cid = e["id"]
        meta = meta_by_id.get(cid)
        if meta is None:
            notes.append(f"{cid}: no chapter file -- kept in _toc.yaml with its title/authors as seed values")
            continue
        corr = meta.get("correspondence")
        people = plans[cid]
        if corr:
            if len(people) == 1:
                people[0]["email"] = str(corr)
            else:
                notes.append(f"{cid}: `correspondence: {corr}` has several authors -- add the email to the right author by hand")
        for p in people:
            if p.get("_filled"):
                notes.append(f"{cid}: affiliation for {p['name']} ({p['affiliation']}) taken from another chapter -- check")
            if not p.get("affiliation"):
                notes.append(f"{cid}: no affiliation known for {p['name']} -- add it to the chapter's author list")
        if meta.get("status") != e.get("status"):
            notes.append(f"{cid}: status  chapter file: {meta.get('status')!r}  vs _toc.yaml: {e.get('status')!r}  -> kept the chapter file's")
        if meta.get("title") != e.get("title"):
            notes.append(f"{cid}: title differs (chapter file wins):  file: {meta.get('title')!r}  toc: {e.get('title')!r}")
        if meta.get("chapter-number") not in (None, e.get("number")):
            notes.append(f"{cid}: chapter-number {meta.get('chapter-number')} in the file vs {e.get('number')} in _toc.yaml")
        if meta.get("affiliation") and e.get("affiliation") and meta["affiliation"] != e["affiliation"]:
            notes.append(f"{cid}: affiliation differs: file {meta['affiliation']!r} vs toc {e['affiliation']!r} -> kept the file's")
    print("\n".join(notes) or "(no disagreements)")

    # new _toc.yaml
    head = TOC.read_text(encoding="utf-8").split("\nchapters:")[0]
    head_lines = [l for l in head.split("\n") if not l.startswith("# Single source") and not l.startswith("# scripts/*.py")
                  and not l.startswith("# status:")]
    out = ["# The volume's STRUCTURE: which chapters there are, their order and their parts.",
           "# Chapter numbers are not written down -- chapters are numbered 1, 2, 3 ... in the order below",
           "# (the introduction/afterword, outside any part, are unnumbered).",
           "# Everything about a chapter itself -- title, authors (each with affiliation, email, ORCID),",
           "# status, abstract -- is in the chapter's own frontmatter (chapters/<id>.md); change it there.",
           "# status: stub | ingested | in-progress | editor-review-needed | author-review | editor-final | done  (in the chapter file)",
           ] + [l for l in head_lines if l.strip()] + ["", "contents:"]
    cur_part = None
    started = False
    for e in entries:
        label = e["id"] + (f"      # {e['note']}" if e.get("note") else "")
        if e.get("title") and e["id"] not in meta_by_id:
            item = [f"- id: {e['id']}", f"  title: {q(e['title'])}", "  authors: " + json.dumps(e.get("authors", []), ensure_ascii=False)]
        else:
            item = [f"- {label}"]
        if e.get("part"):
            if e["part"] != cur_part:
                out.append(f"  - part: {json.dumps(e['part'], ensure_ascii=False)}")
                out.append("    chapters:")
                cur_part = e["part"]
            out += ["      " + l if i == 0 else "      " + l for i, l in enumerate(item)]
        else:
            cur_part = None
            out += ["  " + l for l in item]
    new_toc = "\n".join(out) + "\n"

    # chapter frontmatter
    changes = {}
    for e in entries:
        cid = e["id"]
        if cid not in text_by_id:
            continue
        t = text_by_id[cid]
        m = FM.match(t)
        segs = split_segments(m.group(1))
        keys = [s[0] for s in segs]
        new_segs, placed = [], False
        for key, lines in segs:
            if key == "author":
                new_segs.append(("author", author_block(plans[cid])))
                placed = True
            elif key in DROP:
                continue
            else:
                new_segs.append((key, lines))
        if not placed:
            idx = max([i for i, (k, _) in enumerate(new_segs) if k in ("title", "subtitle")] + [-1]) + 1
            new_segs.insert(idx, ("author", author_block(plans[cid])))
        if "status" not in keys:
            new_segs.append(("status", [f"status: {q(e.get('status', 'stub'))}"]))
        if "title" not in keys:
            new_segs.insert(0, ("title", [f"title: {q(e['title'])}"]))
        new_fm = "\n".join(l for _, ls in new_segs for l in ls)
        new_t = "---\n" + new_fm + "\n---\n" + t[m.end():]
        if new_t != t:
            changes[cid] = new_t

    print(f"\n_toc.yaml: new structure ({len(new_toc.splitlines())} lines); frontmatter changes in {len(changes)} chapter file(s)")
    if not args.apply:
        print("\n--- new _toc.yaml (preview) ---\n" + new_toc)
        for cid in ("06-ellison-platonists", "18-hale-20th-century"):
            if cid in changes:
                print(f"--- {cid}: new frontmatter start ---")
                print(changes[cid].split("\nabstract:")[0][:700])
        print("(dry run -- rerun with --apply)")
        return
    for p in [TOC] + [CHAPTERS / f"{c}.md" for c in changes]:
        shutil.copy2(p, str(p) + ".pre-unify")
    TOC.write_text(new_toc, encoding="utf-8")
    for cid, t in changes.items():
        (CHAPTERS / f"{cid}.md").write_text(t, encoding="utf-8")
    print(f"\nwrote {TOC} and {len(changes)} chapter file(s); backups: *.pre-unify")


if __name__ == "__main__":
    main()
