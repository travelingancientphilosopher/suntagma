"""checks.py --- problems in a chapter file that would otherwise only show up as a warning in the terminal.

Run in the app (no Pandoc needed, so it is instant). Each problem says what is wrong in plain words; some can be fixed
from the Comments page:

  note_missing    [^key] is used in the text but no "[^key]: ..." note exists   -> write the note, or take the mark out
  note_unused     a note "[^key]: ..." that nothing refers to
  note_twice      two notes with the same key
  cite_missing    a citation [@key] whose key is not in the bibliography file
  anchor          a comment whose anchored phrase is no longer in its paragraph  -> move it to the paragraph's last word
  highlight_open  a ==highlight== mark that is not closed
  frontmatter     the header block at the top is not closed
  conflict        the file still holds <<<<<<< ======= >>>>>>> marks                 -> Changes to settle page
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import paths as P

import anchors as AN
import conflicts as CF
import reviewunits as RU

REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
DEF = re.compile(r"^\s*\[\^([^\]\s]+)\]:")
CITE_GROUP = re.compile(r"(?<!\\)\[[^\[\]]*@[^\[\]]*\]")
CITE_KEY = re.compile(r"(?<![\w@\\])@([A-Za-z0-9_][\w:.#$%&\-+?<>~/]*)")


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def bib_keys(root: Path) -> set[str] | None:
    import reader as RD
    name = RD._yaml_value(Path(root), "bibliography")
    p = Path(root) / name if name else None
    if not p or not p.exists():
        return None
    return set(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", p.read_text(encoding="utf-8", errors="replace")))


def _prose_blocks(B: list) -> list[tuple[int, str]]:
    """(index, body) of the blocks that are text, headings or notes, outside code fences and the front matter."""
    out, fence = [], False
    import issues as IS
    skip_until = IS.front_matter_end(B)
    for i, b in enumerate(B):
        n = len(re.findall(r"(?m)^\s*(?:```|~~~)", b.body))
        if (not fence and not n and i >= skip_until and b.body.strip() and RU._cls(b.body) in ("text", "heading", "footnote")
                and not re.match(r"(?:<{7}|={7}|>{7})", b.body)):
            out.append((i, b.body))
        if n % 2:
            fence = not fence
    return out


def _plain_words(text: str) -> list[str]:
    return re.sub(r"[\W_]+", " ", AN.plain(text).lower()).split()


def duplicate_comments(raw: str) -> list[dict]:
    """Pairs of comment threads by the same person that say the same thing (a conversion run left a copy with other
    line breaks). -> [{idx, sig, keep, who, when}] with idx the one to delete: the one that kept less of the layout."""
    import difflib
    import reader as RD
    _, comments = RD.parse_comments(raw)
    items = []
    for c in comments:
        if not c["entries"]:
            continue
        text = "\n".join("\n".join(e["lines"]) for e in c["entries"])
        items.append((c, _plain_words(text), text))
    out, dropped = [], set()
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            ca, wa, ta = items[a]
            cb, wb, tb = items[b]
            if ca["idx"] in dropped or cb["idx"] in dropped or len(wa) < 6 or ca["entries"][0]["who"] != cb["entries"][0]["who"]:
                continue
            if abs(len(wa) - len(wb)) > 0.1 * max(len(wa), len(wb)) or difflib.SequenceMatcher(None, wa, wb, autojunk=False).ratio() < 0.92:
                continue
            score = lambda c, t: (len(c["entries"]), t.count("\n"))   # noqa: E731
            drop, keep = (cb, ca) if score(ca, ta) >= score(cb, tb) else (ca, cb)
            dropped.add(drop["idx"])
            out.append({"idx": drop["idx"], "sig": drop["sig"], "keep": keep["idx"], "who": drop["entries"][0]["who"], "when": drop["entries"][0]["when"][:10]})
    return out


def run_chapter(root: Path, cid: str, raw: str | None = None, keys: set[str] | None = None) -> list[dict]:
    root = Path(root)
    if raw is None:
        raw = (P.chapter_file(root, cid)).read_bytes().decode("utf-8")
    out: list[dict] = []
    n_conf = len(CF.find(raw)) if "<<<<<<<" in raw else 0
    if n_conf:
        out.append({"kind": "conflict", "level": "error", "text": f"{n_conf} place{'s' if n_conf != 1 else ''} in this chapter {'hold' if n_conf != 1 else 'holds'} two versions of the same passage (conflict marks in the file)."})
    B = RU.parse_blocks(raw)
    if raw.startswith("---"):
        import issues as IS
        if IS.front_matter_end(B) == 0:
            out.append({"kind": "frontmatter", "level": "error", "text": "The header block at the top of the file (between the --- lines) is not closed."})
    prose = _prose_blocks(B)
    refs: dict[str, tuple[int, str]] = {}
    defs: dict[str, int] = {}
    dup: list[str] = []
    for i, body in prose:
        for line in body.split("\n"):             # notes may follow each other without a blank line
            d = DEF.match(line)
            if d:
                if d.group(1) in defs:
                    dup.append(d.group(1))
                defs.setdefault(d.group(1), i)
                rest = line[d.end():]
            else:
                rest = line
            for m in REF.finditer(rest):
                refs.setdefault(m.group(1), (i, body))
    for k, (i, body) in refs.items():
        if k not in defs:
            out.append({"kind": "note_missing", "level": "error", "key": k, "n": i, "sig": _md5(body),
                        "text": f"Footnote [^{k}] is used in the text but has no note, so the Word export drops it and numbers after it may be off."})
    for k in dup:
        out.append({"kind": "note_twice", "level": "error", "key": k, "n": defs[k], "text": f"Two notes are called [^{k}]."})
    for k, i in defs.items():
        if k not in refs:
            out.append({"kind": "note_unused", "level": "warn", "key": k, "n": i, "text": f"The note [^{k}] is not referred to anywhere in the text."})
    if keys is not None:
        seen: dict[str, int] = {}
        for i, body in prose:
            for g in CITE_GROUP.finditer(body):
                for m in CITE_KEY.finditer(g.group(0)):
                    key = m.group(1).rstrip(".:;,")
                    if key not in keys:
                        seen.setdefault(key, i)
        for key, i in seen.items():
            out.append({"kind": "cite_missing", "level": "error", "key": key, "n": i, "text": f"The citation @{key} is not in the bibliography file."})
    for a in AN.check(raw):
        out.append({"kind": "anchor", "level": "warn", "idx": a["idx"], "n": a["host"], "sig": a["sig"],
                    "text": f"A comment is anchored to “{a['anchor']}”, but those words are no longer in its paragraph."
                            + (f" It can move to the paragraph's last word (“{a['last']}”); the old words are then noted at the top of the comment." if a["last"] else "")})
    for d in duplicate_comments(raw):
        out.append({"kind": "comment_dup", "level": "warn", "idx": d["idx"], "sig": d["sig"],
                    "text": f"Two comments by {d['who']} ({d['when']}) say the same thing; one is a copy of the other with different line breaks. "
                            "The one that kept less of the layout can be deleted."})
    for i, body in prose:
        if re.sub(r"(?m)^[ \t]*\+[-=:+]*\+[ \t]*$", "", re.sub(r"(?s)<!--.*?-->", "", body)).count("==") % 2:
            out.append({"kind": "highlight_open", "level": "warn", "n": i, "text": "A ==highlight== mark is opened but not closed in this paragraph."})
    return out


def run(root: Path) -> dict[str, list[dict]]:
    root = Path(root)
    keys = bib_keys(root)
    res = {}
    for p in P.chapter_files(root):
        try:
            found = run_chapter(root, p.stem, p.read_bytes().decode("utf-8"), keys)
        except (OSError, UnicodeDecodeError):
            continue
        if found:
            res[p.stem] = found
    return res


def summary(root: Path) -> dict[str, int]:
    return {k: len(v) for k, v in run(root).items()}
