#!/usr/bin/env python3
"""
Style/consistency checks across chapter markdown files. Not a build
blocker -- prints warnings, exits non-zero only if any chapter has a
hard error (currently: a missing @citekey against bib/volume.bib).

Not flagged, on purpose: `# Bibliography` / other H1 headings in the body, straight double quotes (the source
uses them; pandoc curls them on build -- only an odd number of them in one paragraph, or a mix of straight and
curly quotes, is reported), and `\@name` (an escaped @ is text, not a citation).

    python3 scripts/checks/lint.py               # all chapters
    python3 scripts/checks/lint.py CHAPTER_ID     # one chapter
"""
import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chapter_meta

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS, chapter_files
from project import BIB

CITEKEY_RE = re.compile(r"(?<![\w.\\])@([A-Za-z][A-Za-z0-9_:.\-]*)")      # not after a word char, "." or "\" (escaped)
BIBKEY_RE = re.compile(r"@\w+\{([^,]+),")
HEADING_RE = re.compile(r"^(#{1,6})\s")
UNNUMBERED_PREFIXES = ("00-", "99-")        # introduction / afterword: no affiliations required
_NOTED_NO_YAML: list = []                   # print the "PyYAML missing" note once per run, not per chapter


def blank_out(text: str, *patterns: str) -> str:
    """Replace every match of the patterns with spaces, keeping newlines so line numbers still agree."""
    for pat in patterns:
        text = re.sub(pat, lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    return text


def prose_only(text: str) -> str:
    """The chapter with HTML comments (REVIEW blocks, notes), fenced code, inline code and {attribute blocks} blanked."""
    return blank_out(text, r"<!--.*?-->", r"^```.*?^```", r"`[^`\n]*`", r"\{[^{}\n]*\}", r"\\\"")


def load_bibkeys() -> set[str]:
    text = BIB.read_text(encoding="utf-8")
    return set(BIBKEY_RE.findall(text))


def check_chapter(path: Path, bibkeys: set[str]) -> list[str]:
    text = path.read_text(encoding="utf-8")
    warnings = []

    # NFC normalization -- catches stray decomposed diacritics that slipped
    # in from a Word round-trip (esp. polytonic Greek, Arabic, Hebrew).
    if unicodedata.normalize("NFC", text) != text:
        warnings.append("text is not NFC-normalized (run through ingest_docx.py's normalization, or NFC-normalize by hand)")

    # Author metadata: `author:` entries may be {name, affiliation, orcid, email, ...}
    # maps; catch malformed ORCID iDs / maps without a name.
    meta, problem, pmsg = chapter_meta.read_frontmatter(text)
    if problem == "bad-yaml":
        warnings.append(f"frontmatter: {pmsg} -- the other frontmatter checks were skipped")
        meta = None
    elif problem == "no-yaml" and not _NOTED_NO_YAML:
        _NOTED_NO_YAML.append(1)
        warnings.append(f"frontmatter: {pmsg}")
    if isinstance(meta, dict):
        for stale in ("chapter-number", "part"):
            if stale in meta:
                warnings.append(f"frontmatter: `{stale}:` is derived from the chapter's place in _toc.yaml -- remove it from the chapter file")
        if "correspondence" in meta:
            warnings.append("frontmatter: `correspondence:` is now the author's own `email:` in the `author:` list")
        if not meta.get("status"):
            warnings.append("frontmatter: no `status:` (" + " | ".join(chapter_meta.statuses(ROOT)) + ")")
        elif str(meta["status"]) not in chapter_meta.statuses(ROOT) + chapter_meta.STATUSES:
            warnings.append(f"frontmatter: unknown `status: {meta['status']}` (" + " | ".join(chapter_meta.statuses(ROOT)) + ")")
        raw_authors = meta.get("author")
        names_only = isinstance(raw_authors, (str, list)) and all(isinstance(x, str) for x in (raw_authors if isinstance(raw_authors, list) else [raw_authors]))
        # the introduction and afterword carry no affiliations by design
        wants_affil = path.stem[:1].isdigit() and not path.stem.startswith(UNNUMBERED_PREFIXES)
        if wants_affil and names_only and not meta.get("affiliation"):
            warnings.append("frontmatter: authors have no affiliation -- write `author:` as a list of {name, affiliation, email} maps")
        elif wants_affil and isinstance(raw_authors, list):
            for a_ in raw_authors:
                if isinstance(a_, dict) and a_.get("name") and not a_.get("affiliation") and not meta.get("affiliation"):
                    warnings.append(f"frontmatter: no affiliation for {a_['name']}")
    if isinstance(meta, dict):
        authors = meta.get("author")
        for a_ in (authors if isinstance(authors, list) else [authors]):
            if not isinstance(a_, dict):
                continue
            if not a_.get("name"):
                warnings.append("frontmatter: an author entry has no `name:`")
            orcid = a_.get("orcid")
            if orcid and not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", str(orcid)):
                warnings.append(f"frontmatter: ORCID iD for {a_.get('name', '?')} should look like 0000-0002-1825-0097 (got {orcid!r})")

    # Citation keys must resolve against the shared bibliography. A bare
    # "@" followed by a capital-letter run inside a footnote is usually a
    # real citation; this is intentionally permissive to avoid false
    # positives on email addresses or code spans, which are rare here.
    scan = blank_out(text, r"<!--.*?-->", r"^```.*?^```", r"`[^`\n]*`")      # not inside comments / code
    for m in CITEKEY_RE.finditer(scan):
        key = m.group(1).rstrip(".:-")                 # trailing sentence punctuation is not part of a key
        if key not in bibkeys:
            line_no = text.count("\n", 0, m.start()) + 1
            warnings.append(f"line {line_no}: citation key @{key} not found in {BIB.name}")

    # (No heading-depth rule: a body `# Bibliography` / other H1 is fine.)

    # Dash convention: flag stray " - " (likely meant as an em/en-dash)
    # separately from legitimate hyphenated compounds.
    for i, line in enumerate(text.splitlines(), start=1):
        if re.search(r"\S \- \S", line):
            warnings.append(f"line {i}: bare ' - ' -- check whether this should be an em-dash (--) or en-dash")

    # Double quotes. The source uses straight quotes and pandoc's `smart` extension curls them on build, so
    # their presence is not reported. Two things that really go wrong are:
    #  * an odd number of straight quotes in one paragraph (a stray or unclosed quote: pandoc then guesses
    #    the direction of the rest wrongly);
    #  * straight and curly double quotes mixed in one chapter (usually pasted text).
    body_start = chapter_meta.split_frontmatter(text)[1]
    prose = " " * body_start + prose_only(text)[body_start:]
    line_no = 1
    for block in re.split(r"(\n[ \t]*\n)", prose):
        if block.strip() and not block.lstrip().startswith(">") and block.count('"') % 2:   # a block quote may span paragraphs
            first = next((ln for ln in block.split("\n") if ln.strip()), "").strip()
            lead = len(block) - len(block.lstrip("\n \t"))
            at = line_no + block[:lead].count("\n")
            warnings.append(f'line {at}: odd number of straight double quotes ({block.count(chr(34))}) in this paragraph -- '
                            f'stray or unclosed? "{first[:60]}..."')
        line_no += block.count("\n")
    straight, curly = prose.count('"'), len(re.findall("[\u201c\u201d\u201e]", prose))
    if straight and curly:
        warnings.append(f"mixed double quotes: {straight} straight and {curly} curly (\u201c \u201d) -- pandoc leaves curly ones as they are; "
                        f"make them consistent if that is not intended")

    return warnings


def main():
    bibkeys = load_bibkeys()
    only = sys.argv[1] if len(sys.argv) > 1 else None

    had_error = False
    if not only:
        import toc as tocmod
        _, entries = tocmod.load()
        ids = {e.id for e in entries}
        for e in entries:
            if not e.path.exists():
                print(f"\n_toc.yaml: {e.id} is listed but {e.path} does not exist (run scripts/ingest/scaffold_chapters.py)")
        for p_ in chapter_files("[0-9]*.md"):
            if p_.stem not in ids:
                print(f"\n{p_.name}: not listed in _toc.yaml (so it is left out of the volume build)")
    for path in chapter_files():
        if path.name.startswith("_"):
            continue
        if only and path.stem != only:
            continue
        warnings = check_chapter(path, bibkeys)
        if warnings:
            print(f"\n{path.name}:")
            for w in warnings:
                print(f"  - {w}")
                if "not found in bib/volume.bib" in w:
                    had_error = True

    if had_error:
        print("\nlint: missing citation keys found (see above)")
        sys.exit(1)
    print("\nlint: done" + (" (no missing citation keys)" if not only else ""))


if __name__ == "__main__":
    main()
