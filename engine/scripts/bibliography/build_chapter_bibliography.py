#!/usr/bin/env python3
"""
Works from a chapter's OWN typed bibliography section (the "Bibliographical
references" / "Bibliography" / "References" list an author submits at the
end of their chapter, parsed via parse_bibliography.py) rather than from
footnote citations -- unlike link_citations.py, which starts from
"Author Year" citations in the footnotes and is only useful when most of
those already exist in your master bib. If your master bib barely
overlaps with a given chapter (the common case for a chapter's older/
niche sources), that approach mostly reports "no match" noise; this
script instead walks the author's own reference list, since that's a
complete inventory of what the chapter actually needs in bib/volume.bib.

For every entry in the chapter's typed bibliography:
  - if it matches an entry in --master-bib (by surname(s) + year, same
    matching rule as link_citations.py) -- take THAT entry (it'll have
    real, complete BibLaTeX fields) and queue it for bib/volume.bib.
  - if it doesn't match anything in --master-bib -- draft a BibTeX entry
    from the typed reference itself (via parse_bibliography.py) and queue
    that instead, tagged `note = {AUTO-GENERATED from typed bibliography
    -- verify. ...}` same as link_citations.py's --parse-unmatched path.
  - if it matches more than one master-bib entry, or doesn't parse at
    all, it's left out and reported for you to handle by hand.

Also flags likely duplicates within the chapter's own list -- two entries
that parsed to the same citekey (surname+year clash, e.g. two different
1998 items by the same first author with no a/b suffix in the original)
-- since that's the other thing worth checking before trusting this.

    python3 scripts/bibliography/build_chapter_bibliography.py \\
        --md chapters/16-gourinat-19th-century-philologists.md \\
        --master-bib ~/Zotero/my-library.bib

Dry run by default -- prints a report, changes nothing. Add --apply to
append the queued entries to bib/volume.bib (skipping any key already
there, same as link_citations.py).
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import argparse
from collections import defaultdict
from pathlib import Path

import parse_bibliography as bibparse
from link_citations import (
    VOLUME_BIB,
    existing_keys,
    find_candidates as find_master_candidates,
    load_bib_index,
    serialize_entry,
)


def _norm_title(t: str) -> str:
    import re, unicodedata
    t = unicodedata.normalize("NFKD", t or "").lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _narrow_by_title(candidates, parsed):
    """Keep the master-bib candidates whose title agrees with the typed
    entry's title (one is a prefix of the other, or they're very similar)."""
    import difflib
    want = _norm_title(parsed["fields"].get("title", ""))
    if not want:
        return candidates
    keep = []
    for c in candidates:
        try:
            have = _norm_title(c.fields_dict["title"].value)
        except Exception:
            have = _norm_title(next((f.value for f in c.fields if f.key.lower() == "title"), ""))
        if not have:
            continue
        if have.startswith(want[:25]) or want.startswith(have[:25]) or \
                difflib.SequenceMatcher(None, want, have).ratio() >= 0.8:
            keep.append(c)
    return keep or candidates


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", required=True, type=Path)
    ap.add_argument("--master-bib", required=True, type=Path)
    ap.add_argument("--apply", action="store_true", help="append queued entries to bib/volume.bib (default: dry run)")
    args = ap.parse_args()

    # `make MASTERBIB=~/...` doesn't go through shell tilde-expansion the
    # way a typed command line would, so a literal "~" can reach here
    # unexpanded -- expand it ourselves rather than depend on the caller.
    args.master_bib = args.master_bib.expanduser()

    text = args.md.read_text(encoding="utf-8")
    raw_entries = bibparse.extract_bibliography_entries(text)
    if not raw_entries:
        print(f"{args.md.name}: no typed bibliography section found "
              "(looked for a heading like 'Bibliographical references' / 'Bibliography' / 'References')")
        return
    print(f"{args.md.name}: found {len(raw_entries)} entr{'y' if len(raw_entries)==1 else 'ies'} "
          "in the chapter's own typed bibliography\n")

    master_index = load_bib_index(args.master_bib)
    already_in_volume = existing_keys(VOLUME_BIB)

    parsed_by_key: dict[str, list[dict]] = defaultdict(list)
    unparsed: list[str] = []
    prev_author = None
    for raw in raw_entries:
        parsed = bibparse.parse_bib_entry(raw, prev_author)
        # "\\_\\_\\_\\_. 1992. ..." repeats the previous entry's author
        if not bibparse.REPEAT_AUTHOR_RE.match(raw.strip()):
            prev_author = bibparse.author_of(raw) or prev_author
        if parsed is None:
            unparsed.append(raw)
            continue
        parsed["_raw"] = raw
        parsed_by_key[parsed["key"]].append(parsed)

    to_write: list[tuple[str, str]] = []  # (key, bibtex text)
    found_in_master: list[str] = []
    drafted: list[str] = []
    ambiguous: list[tuple[str, list[str]]] = []
    duplicate_keys: list[str] = []

    for key, group in sorted(parsed_by_key.items()):
        if len(group) > 1:
            duplicate_keys.append(key)
        for parsed in group:
            candidates = find_master_candidates(parsed["surnames"], parsed["year"], master_index)
            if len(candidates) > 1:
                # several works by the same author in one year (1990a/1990b):
                # the master bib has no a/b suffix, so tell them apart by title
                candidates = _narrow_by_title(candidates, parsed)
            if len(candidates) == 1:
                entry = candidates[0]
                found_in_master.append(entry.key)
                to_write.append((entry.key, serialize_entry(entry)))
            elif len(candidates) > 1:
                ambiguous.append((parsed["_raw"], [c.key for c in candidates]))
            else:
                drafted.append(key)
                to_write.append((key, bibparse.entry_to_bibtex(parsed)))

    print(f"{len(found_in_master)} found in master bib, {len(drafted)} drafted from the typed reference, "
          f"{len(ambiguous)} ambiguous, {len(unparsed)} couldn't be parsed at all\n")

    if found_in_master:
        print("found in master bib:")
        for k in found_in_master:
            tag = "already in bib/volume.bib" if k in already_in_volume else "new -> bib/volume.bib"
            print(f"  @{k} ({tag})")
        print()

    if drafted:
        print("NOT in master bib -- drafted from the typed reference (verify before trusting):")
        for k in drafted:
            tag = "already in bib/volume.bib" if k in already_in_volume else "new -> bib/volume.bib"
            print(f"  @{k} ({tag})")
        print()

    if duplicate_keys:
        print("possible duplicates -- more than one chapter entry parsed to the same key "
              "(same first author + year, no a/b suffix in the original -- check these by hand):")
        for k in duplicate_keys:
            for parsed in parsed_by_key[k]:
                print(f"  @{k}: {parsed['_raw'][:100]!r}")
        print()

    if ambiguous:
        print("ambiguous -- more than one master-bib candidate, left out (resolve by hand):")
        for raw, keys in ambiguous:
            print(f"  {raw[:100]!r} -- candidates: {', '.join(keys)}")
        print()

    if unparsed:
        print("couldn't be parsed at all -- doesn't match the 'Author(s) (Year), ...' shape "
              "(add to bib/volume.bib by hand):")
        for raw in unparsed:
            print(f"  {raw[:100]!r}")
        print()

    if not args.apply:
        print("(dry run -- nothing written; rerun with --apply to append the new entries above to bib/volume.bib)")
        return

    if duplicate_keys:
        raise SystemExit(
            f"refusing to write: {len(duplicate_keys)} key(s) above are ambiguous within this chapter's own "
            "typed bibliography (same author+year, no a/b suffix) -- writing now would silently keep only one "
            "of each colliding pair and drop the other. Disambiguate them in the chapter's typed bibliography "
            "(e.g. give the two Lamarque 2011 entries distinct years like (2011a)/(2011b)) and rerun."
        )

    # duplicate_keys is empty at this point (checked above), so each key
    # in to_write is unique -- no further dedup needed.
    new_items = [(k, bibtex) for k, bibtex in to_write if k not in already_in_volume]

    if not new_items:
        print("nothing new to add -- everything queued is already in bib/volume.bib")
        return

    addition = "\n\n" + "\n\n".join(bibtex for _, bibtex in new_items) + "\n"
    with VOLUME_BIB.open("a", encoding="utf-8") as f:
        f.write(addition)
    print(f"appended {len(new_items)} new entr{'y' if len(new_items)==1 else 'ies'} to {VOLUME_BIB}")


if __name__ == "__main__":
    main()
