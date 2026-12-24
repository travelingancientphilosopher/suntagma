#!/usr/bin/env python3
"""git diff driver (textconv): show markdown with ONE SENTENCE PER LINE.

Display only -- git runs this on both sides of a diff and diffs the output,
so a changed sentence shows as one changed line instead of a whole changed
paragraph. The files themselves, and what git stores, are never touched.

    python3 scripts/common/sentence_textconv.py chapters/00-introduction.md

Set up with `make setup-git` (needs the `diff=sentences` line in
.gitattributes). Skipped (printed as they are): YAML front matter, headings,
tables, code fences, HTML comments (REVIEW blocks), `:::` fences, and image
lines. Each physical line is split on its own, so footnote definitions and
block quotes keep their prefixes. Splitting is heuristic: it does not split
after known abbreviations (ed., Fr., Vol., p., e.g., et al. ...) or after a
single-capital initial ("M. L. West"), and only before an uppercase letter,
a quote, a bracket or an opening emphasis mark.
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
import sys

ABBR = {
    "ed", "eds", "trans", "transl", "fr", "frr", "vol", "vols", "p", "pp", "e.g", "i.e", "cf", "esp", "ch", "chs",
    "no", "nos", "st", "dr", "mr", "mrs", "prof", "ca", "c", "fl", "vs", "repr", "edn", "op", "cit", "al", "ff", "n",
    "nn", "gk", "lat", "s.v", "sc", "viz", "rev", "ms", "mss", "ibid", "idem", "id", "l", "ll", "col", "cols", "fol",
    "fols", "bk", "bks", "pt", "pts", "suppl", "app", "fig", "figs", "lib", "tom", "ser", "cod", "codd", "app", "sq", "sqq",
}
BOUNDARY = re.compile(r'([.!?…]["\'”’)\]»*_]*(?:\[\^[^\]\s]+\])*)(\s+)(?=["“‘(\[*_«À-ÖØ-ÞA-Z0-9Ͱ-Ͽἀ-῿])')


def split_sentences(line: str) -> list[str]:
    out, start = [], 0
    for m in BOUNDARY.finditer(line):
        before = line[start:m.start(1)]
        word = re.findall(r"[\w.]+$", re.sub(r"[*_\]\)'\"”’»]+$", "", before))
        tok = word[0].lower().rstrip(".") if word else ""
        mark = m.group(1)[0]
        if mark == ".":
            if tok in ABBR or re.fullmatch(r"[A-ZÀ-ÖØ-Þ]", word[0].rstrip(".") if word else ""):
                continue
        out.append(line[start:m.end(1)])
        start = m.end()
    out.append(line[start:])
    return out


def convert(text: str) -> str:
    lines = text.split("\n")
    res, i, n = [], 0, len(lines)
    if lines and lines[0].strip() == "---":                 # YAML front matter
        res.append(lines[0]); i = 1
        while i < n:
            res.append(lines[i]); i += 1
            if lines[i - 1].strip() in ("---", "..."):
                break
    in_code = in_comment = False
    for line in lines[i:]:
        s = line.strip()
        if in_comment:
            res.append(line)
            if "-->" in line:
                in_comment = False
            continue
        if s.startswith("```") or s.startswith("~~~"):
            in_code = not in_code; res.append(line); continue
        if in_code:
            res.append(line); continue
        if s.startswith("<!--"):
            res.append(line)
            if "-->" not in line:
                in_comment = True
            continue
        if (not s or s.startswith("#") or s.startswith("|") or s.startswith(":::") or s.startswith("![")
                or re.match(r"[-*_]{3,}$", s) or s.startswith("<")):
            res.append(line); continue
        parts = split_sentences(line)
        res.extend(parts)
    return "\n".join(res)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    with open(sys.argv[1], encoding="utf-8") as fh:
        sys.stdout.write(convert(fh.read()))
