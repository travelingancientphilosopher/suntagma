#!/usr/bin/env python3
"""
The volume's BibLaTeX file (bib/volume.bib), read and changed safely, plus an audit of how the chapters use it.
Standard library only; every command prints JSON with --json (the app reads that).

    python3 scripts/bibliography/bibfile.py audit [--json]      # cited-but-missing, unused, drafts, odd entries, per-chapter unresolved
    python3 scripts/bibliography/bibfile.py show KEY            # one entry, as it stands in the file
    python3 scripts/bibliography/bibfile.py draft --text "Burckhardt, J. 1977. Griechische ... Munich: dtv."
    python3 scripts/bibliography/bibfile.py put  --file entry.bib [--replace KEY]   # or the entry on stdin; add or replace ONE entry
    python3 scripts/bibliography/bibfile.py delete KEY [KEY ...] [--only-unused]
    python3 scripts/bibliography/bibfile.py sort [--apply]      # opt-in: put the whole file in key order (a one-time big diff)

Writing: the new text is checked first (one entry, braces balanced, a usable key, no clash with another entry), the
file is replaced atomically, and the previous version is kept in build/bib-backups/ (the latest 30). A new entry is
inserted next to the entry whose key sorts just before it, so the file stays merge-friendly without being re-sorted.
Nothing here ever touches a chapter.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

try:
    from project import ROOT, CHAPTERS, BIB, chapter_files
except Exception:                                     # run outside the volume (tests)
    ROOT = Path(os.environ.get("VOLUME_ROOT", ".")).resolve()
    CHAPTERS = ROOT / "chapters"
    BIB = ROOT / "bib" / "volume.bib"

    def chapter_files(pattern: str = "*.md") -> list:
        return sorted(CHAPTERS.glob(pattern))

BACKUPS = ROOT / "build" / "bib-backups"

ENTRY_START = re.compile(r"^[ \t]*@([A-Za-z]+)[ \t]*([{(])", re.M)
NON_ENTRIES = {"comment", "string", "preamble"}
KNOWN_TYPES = {
    "article", "book", "mvbook", "inbook", "bookinbook", "suppbook", "booklet", "collection", "mvcollection",
    "incollection", "suppcollection", "manual", "misc", "online", "patent", "periodical", "suppperiodical",
    "proceedings", "mvproceedings", "inproceedings", "reference", "mvreference", "inreference", "report",
    "set", "thesis", "unpublished", "xdata", "software", "dataset", "artwork", "audio", "image", "music",
    "performance", "review", "standard", "video", "commentary", "legislation", "legal", "letter", "jurisdiction",
    "customa", "customb", "customc", "customd", "custome", "customf", "conference", "electronic", "masterthesis",
    "phdthesis", "techreport", "www", "inreference",
}
KEY_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_:.\-/+]*$")
FIELD_START = re.compile(r"([A-Za-z][A-Za-z0-9_\-]*)\s*=\s*", re.S)
AUTO_MARK = "AUTO-GENERATED"


class BibError(Exception):
    pass


# --------------------------------------------------------------------------------------------- reading ---

def _match_close(text: str, i: int) -> int:
    """text[i] is '{' or '(' opening an entry; the index just past the matching close, or -1."""
    opener = text[i]
    if opener == "(":
        j = text.find(")", i)
        return j + 1 if j >= 0 else -1
    depth = 0
    k = i
    n = len(text)
    while k < n:
        c = text[k]
        if c == "\\":
            k += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return k + 1
        k += 1
    return -1


def split_file(text: str) -> tuple[list[dict], list[str]]:
    """The entries of a .bib text in file order: {type, key, start, end, raw}; and problems found while scanning."""
    entries, problems = [], []
    pos = 0
    while True:
        m = ENTRY_START.search(text, pos)
        if not m:
            break
        etype = m.group(1)
        open_at = m.end() - 1
        end = _match_close(text, open_at)
        if end < 0:
            problems.append(f"line {text.count(chr(10), 0, m.start()) + 1}: unbalanced braces in @{etype}")
            pos = m.end()
            continue
        if etype.lower() in NON_ENTRIES:
            pos = end
            continue
        km = re.match(r"\s*([^,\s{}]+)\s*,", text[open_at + 1:end])
        key = km.group(1) if km else ""
        start = m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
        if not key:
            problems.append(f"line {text.count(chr(10), 0, m.start()) + 1}: @{etype} without a key")
        entries.append({"type": etype, "key": key, "start": start, "end": end, "raw": text[start:end]})
        pos = end
    return entries, problems


def parse_fields(raw: str) -> dict[str, str]:
    """Field name (lower case) -> value (outer braces/quotes removed), from one entry's text. Tolerant, not a full parser."""
    m = re.match(r"\s*@\w+\s*[{(]\s*[^,\s]+\s*,", raw)
    body = raw[m.end():] if m else raw
    body = body.rstrip().rstrip("})").rstrip()
    out: dict[str, str] = {}
    i = 0
    while True:
        fm = FIELD_START.search(body, i)
        if not fm:
            break
        j = fm.end()
        if j >= len(body):
            break
        c = body[j]
        if c == "{":
            e = _match_close(body, j)
            if e < 0:
                break
            val = body[j + 1:e - 1]
        elif c == '"':
            e = j + 1
            while e < len(body) and not (body[e] == '"' and body[e - 1] != "\\"):
                e += 1
            val = body[j + 1:e]
            e += 1
        else:
            mm = re.match(r"[^,]*", body[j:])
            val = mm.group(0).strip()
            e = j + len(mm.group(0))
        out.setdefault(fm.group(1).lower(), re.sub(r"\s+", " ", val).strip())
        i = e
    return out


def load(path: Path = BIB) -> dict:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    entries, problems = split_file(text)
    by_key: dict[str, list[dict]] = {}
    for e in entries:
        by_key.setdefault(e["key"], []).append(e)
    return {"text": text, "entries": entries, "problems": problems, "by_key": by_key}


def brief(e: dict) -> dict:
    f = parse_fields(e["raw"])
    who = f.get("author") or f.get("editor") or f.get("translator") or ""
    return {"key": e["key"], "type": e["type"], "author": clean(who), "year": f.get("year") or (f.get("date") or "")[:4],
            "title": clean(f.get("title", "")), "draft": AUTO_MARK in f.get("annote", ""),
            "journal": clean(f.get("journal") or f.get("booktitle") or "")}


def clean(s: str) -> str:
    s = re.sub(r"\\[a-zA-Z]+\s*", "", s)
    return re.sub(r"[{}]", "", s).strip()


# ------------------------------------------------------------------------------------------- chapters ---

CITE_BRACKET = re.compile(r"\[[^\[\]]*@[^\[\]]*\]")
KEY_IN = re.compile(r"(?<![\w@])@([A-Za-z0-9_][\w:.\-/+]*)")
COMMENT = re.compile(r"<!--.*?-->", re.S)
REPORT_RE = re.compile(r"<!--\s*REVIEW at top\s*\n- \*\*link-citations\*\*.*?-->", re.S)
REPORT_ITEM = re.compile(r"^\s+- (?P<cite>.+?) --- (?P<reason>.+)$", re.M)


def chapter_ids() -> list[str]:
    return sorted(p.stem for p in chapter_files())


def cited_in(md: str) -> set[str]:
    """Citation keys a chapter uses: [@key] citations anywhere (comments excluded) and its `nocite:` list."""
    body = COMMENT.sub("", md)
    keys: set[str] = set()
    fm = re.match(r"\A---\n(.*?)\n---\n", body, re.S)
    if fm:
        nm = re.search(r"^nocite:\s*(?:\|\s*\n((?:[ \t]+.*\n?)+)|(.*))$", fm.group(1) + "\n", re.M)
        if nm:
            keys |= {k.rstrip(".:-") for k in KEY_IN.findall(nm.group(1) or nm.group(2) or "")}
        body = body[fm.end():]
    for b in CITE_BRACKET.findall(body):
        keys |= {k.rstrip(".:-") for k in KEY_IN.findall(b)}
    return keys


def unresolved_in(md: str) -> list[dict]:
    m = REPORT_RE.search(md)
    if not m:
        return []
    return [{"cite": i.group("cite").strip(), "reason": i.group("reason").strip()} for i in REPORT_ITEM.finditer(m.group(0))]


def audit(path: Path = BIB) -> dict:
    b = load(path)
    keys = set(b["by_key"])
    per_chapter: dict[str, dict] = {}
    used: dict[str, list[str]] = {}
    for cid in chapter_ids():
        md = (CHAPTERS / f"{cid}.md").read_text(encoding="utf-8")
        cited = cited_in(md)
        for k in cited:
            used.setdefault(k, []).append(cid)
        per_chapter[cid] = {"cited": len(cited), "missing": sorted(cited - keys), "unresolved": unresolved_in(md)}
    unused = sorted(k for k in keys if k not in used)
    unused_info = [brief(b["by_key"][k][0]) for k in unused]
    drafts = [brief(e) | {"chapters": sorted(used.get(e["key"], []))} for e in b["entries"] if AUTO_MARK in parse_fields(e["raw"]).get("annote", "")]
    odd, incomplete = [], []
    for e in b["entries"]:
        f = parse_fields(e["raw"])
        if e["type"].lower() not in KNOWN_TYPES:
            odd.append({"key": e["key"], "type": e["type"]})
        gaps = [n for n, ok in (("author/editor", f.get("author") or f.get("editor") or f.get("translator")),
                                ("title", f.get("title")), ("year/date", f.get("year") or f.get("date"))) if not ok]
        if gaps:
            incomplete.append({"key": e["key"], "missing": gaps})
    dups = sorted(k for k, v in b["by_key"].items() if len(v) > 1)
    return {
        "entries": len(b["entries"]), "problems": b["problems"], "duplicate_keys": dups,
        "drafts": drafts, "unused": unused, "unused_info": unused_info, "odd_types": odd, "incomplete": incomplete,
        "missing_total": sum(len(c["missing"]) for c in per_chapter.values()),
        "unresolved_total": sum(len(c["unresolved"]) for c in per_chapter.values()),
        "chapters": per_chapter,
        "sorted": [e["key"].lower() for e in b["entries"]] == sorted(e["key"].lower() for e in b["entries"]),
    }


# ------------------------------------------------------------------------------------------- writing ---

def check_entry(text: str) -> tuple[str, str]:
    """(type, key) of text that must hold exactly one well-formed entry; BibError otherwise."""
    text = text.strip()
    if not text:
        raise BibError("the entry is empty")
    entries, problems = split_file(text)
    if problems:
        raise BibError(problems[0])
    if len(entries) != 1:
        raise BibError(f"expected one entry, found {len(entries)}")
    e = entries[0]
    if text[:e["start"]].strip() or text[e["end"]:].strip():
        raise BibError("there is text outside the entry (before @ or after the closing brace)")
    if not KEY_OK.match(e["key"]):
        raise BibError(f"the key {e['key']!r} has characters a citation cannot use")
    if "=" not in e["raw"]:
        raise BibError("the entry has no fields")
    return e["type"], e["key"]


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dest = BACKUPS / f"{path.stem}.{datetime.datetime.now():%Y%m%d-%H%M%S-%f}.bib"
    dest.write_bytes(path.read_bytes())
    for old in sorted(BACKUPS.glob(f"{path.stem}.*.bib"))[:-30]:
        old.unlink(missing_ok=True)
    return dest


def _write(path: Path, new_text: str, expect_keys: set[str]) -> Path | None:
    entries, problems = split_file(new_text)
    got = {e["key"] for e in entries}
    if problems or got != expect_keys or len(entries) != len(got):
        raise BibError("refusing to write: the result would not parse cleanly "
                       f"({(problems or ['keys differ from what was expected'])[0]})")
    bak = _backup(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".volume.bib.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(new_text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return bak


def put(entry_text: str, replace: str | None = None, path: Path = BIB, base_md5: str | None = None) -> dict:
    """Add one entry, or replace the entry `replace`. `base_md5`: the file's checksum when the editor was opened;
    a mismatch (someone, or a pull, changed the file meanwhile) refuses instead of overwriting."""
    etype, key = check_entry(entry_text)
    b = load(path)
    if base_md5 and hashlib.md5(b["text"].encode("utf-8")).hexdigest() != base_md5:
        raise BibError("volume.bib changed since you opened this entry -- reload the page and try again")
    if b["problems"]:
        raise BibError("volume.bib has parse problems already (" + b["problems"][0] + "); fix those first")
    text = b["text"]
    entry_text = entry_text.strip()
    if replace and replace in b["by_key"]:
        if key != replace and key in b["by_key"]:
            raise BibError(f"another entry already has the key {key}")
        old = b["by_key"][replace][0]
        new_text = text[:old["start"]] + entry_text + text[old["end"]:]
        action = "replaced" if key == replace else f"replaced (key {replace} -> {key})"
        keys = (set(b["by_key"]) - {replace}) | {key}
    else:
        if key in b["by_key"]:
            raise BibError(f"the key {key} already exists -- edit that entry, or choose another key")
        before = [e for e in b["entries"] if e["key"].lower() < key.lower()]
        if before:
            pred = max(before, key=lambda e: (e["key"].lower(), e["start"]))
            tail = text[pred["end"]:]
            new_text = text[:pred["end"]] + "\n\n" + entry_text + ("" if tail.startswith("\n\n") else "\n") + tail
        else:                                           # sorts before everything: right after the header
            first = b["entries"][0]["start"] if b["entries"] else len(text)
            new_text = text[:first] + entry_text + "\n\n" + text[first:]
        action = "added"
        keys = set(b["by_key"]) | {key}
    bak = _write(path, new_text, keys)
    return {"ok": True, "action": action, "key": key, "backup": str(bak) if bak else None,
            "md5": hashlib.md5(new_text.encode("utf-8")).hexdigest()}


def delete(keys, path: Path = BIB, only_unused: bool = False) -> dict:
    """Remove entries (one write, one backup). only_unused: refuse any key a chapter cites or lists in `nocite`."""
    keys = [keys] if isinstance(keys, str) else list(dict.fromkeys(keys))
    b = load(path)
    missing = [k for k in keys if k not in b["by_key"]]
    if missing:
        raise BibError("no entry " + ", ".join(missing))
    if only_unused:
        cited = {k for cid in chapter_ids() for k in cited_in((CHAPTERS / f"{cid}.md").read_text(encoding="utf-8"))}
        inuse = [k for k in keys if k in cited]
        if inuse:
            raise BibError("still cited, not deleted: " + ", ".join(inuse))
    t = b["text"]
    spans = sorted(((b["by_key"][k][0]["start"], b["by_key"][k][0]["end"]) for k in keys), reverse=True)
    for s, e in spans:                                  # remove each entry and the blank line(s) after it
        end, n = e, 0
        while t[end:end + 1] == "\n" and n < 2:
            end += 1
            n += 1
        t = t[:s] + t[end:]
    bak = _write(path, t, set(b["by_key"]) - set(keys))
    return {"ok": True, "action": "deleted", "keys": keys, "count": len(keys), "backup": str(bak) if bak else None}


def sort_file(path: Path = BIB, apply: bool = False) -> dict:
    b = load(path)
    es = b["entries"]
    order = sorted(range(len(es)), key=lambda i: (es[i]["key"].lower(), i))
    moved = sum(1 for a, b2 in zip(es, es[1:]) if a["key"].lower() > b2["key"].lower())   # adjacent pairs out of order
    res = {"entries": len(es), "out_of_order_pairs": moved, "applied": False}
    if apply and moved:
        head = b["text"][:es[0]["start"]] if es else b["text"]
        new_text = head + "\n\n".join(es[i]["raw"] for i in order) + "\n"
        res["backup"] = str(_write(path, new_text, {e["key"] for e in es}))
        res["applied"] = True
    return res


def suggest_key(key: str, path: Path = BIB) -> str:
    keys = set(load(path)["by_key"])
    if key not in keys:
        return key
    for s in "abcdefghijklmnopqrstuvwxyz":
        if key + s not in keys:
            return key + s
    return key + "x"


def draft(text: str, path: Path = BIB) -> dict:
    """A BibLaTeX draft from a typed reference, flagged AUTO-GENERATED; the key is made unique."""
    import parse_bibliography as bp
    parsed = bp.parse_bib_entry(text.strip(), None)
    if not parsed:
        return {"ok": False, "error": "could not read that as a reference -- try 'Surname, I. Year. Title. Place: Publisher.'"}
    parsed["key"] = suggest_key(parsed["key"], path)
    return {"ok": True, "key": parsed["key"], "bibtex": bp.entry_to_bibtex(parsed)}


def show(key: str, path: Path = BIB) -> dict:
    b = load(path)
    if key not in b["by_key"]:
        raise BibError(f"no entry {key}")
    e = b["by_key"][key][0]
    return {"key": key, "raw": e["raw"], "brief": brief(e), "md5": hashlib.md5(b["text"].encode("utf-8")).hexdigest()}


def file_md5(path: Path = BIB) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest() if path.exists() else ""


# -------------------------------------------------------------------------------------------- command line ---

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bib", type=Path, default=BIB)
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("audit")
    s = sub.add_parser("show"); s.add_argument("key")
    s = sub.add_parser("draft"); s.add_argument("--text", required=True)
    s = sub.add_parser("put"); s.add_argument("--file", type=Path); s.add_argument("--replace"); s.add_argument("--base-md5")
    s = sub.add_parser("delete"); s.add_argument("keys", nargs="+"); s.add_argument("--only-unused", action="store_true")
    s = sub.add_parser("sort"); s.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    try:
        if a.cmd == "audit":
            out = audit(a.bib)
        elif a.cmd == "show":
            out = show(a.key, a.bib)
        elif a.cmd == "draft":
            out = draft(a.text, a.bib)
        elif a.cmd == "put":
            out = put(a.file.read_text(encoding="utf-8") if a.file else sys.stdin.read(), a.replace, a.bib, a.base_md5)
        elif a.cmd == "delete":
            out = delete(a.keys, a.bib, a.only_unused)
        else:
            out = sort_file(a.bib, a.apply)
    except BibError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(1)
    if a.json or a.cmd in ("put", "delete", "draft"):
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    if a.cmd == "audit":
        print(f"{out['entries']} entries; {len(out['drafts'])} auto-generated drafts to verify; {len(out['unused'])} never cited; "
              f"{out['missing_total']} cited keys missing; {out['unresolved_total']} unresolved citations; "
              f"{len(out['odd_types'])} odd entry types; {len(out['incomplete'])} incomplete; sorted: {out['sorted']}")
        for cid, c in out["chapters"].items():
            if c["missing"] or c["unresolved"]:
                print(f"  {cid}: {len(c['missing'])} missing keys, {len(c['unresolved'])} unresolved")
    else:
        print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
