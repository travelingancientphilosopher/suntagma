#!/usr/bin/env python3
"""
Reader for chapters/_toc.yaml, shared by assemble_volume.py, wordcount.py,
scaffold_chapters.py and lint.py.

_toc.yaml holds only the volume's STRUCTURE -- which chapters exist, in what
order, grouped into which parts:

    contents:
      - 00-introduction                  # before the first part: front matter (unnumbered)
      - part: "I. Antiquity and Late Antiquity"
        chapters:
          - 01-smith-aristotle       # chapters are numbered 1, 2, 3 ... in this order
          - 02-jones-diogenes-laertius
      - 99-afterword                # after the last part: back matter (unnumbered)

Everything about a chapter itself -- title, authors (each with affiliation,
email, ORCID), status, abstract -- lives in the chapter's own frontmatter
(chapters/<id>.md); nothing is written down twice. Number and part are
derived from the position here. An entry may also be a map
`{id: ..., title: ..., authors: [...]}` for a chapter whose file does not exist
yet: scaffold_chapters.py uses those seed values once to create the stub.
`short-title: "..."` in such a map is the simplified title used in the proposal's
list of contributors (Entry.short_title); it is not copied into the chapter file.
"""
from __future__ import annotations

import sys as _sys, pathlib as _pl  # every scripts/<group>/ folder is importable by bare module name
_sys.path[:0] = [str(_p) for _p in _pl.Path(__file__).resolve().parents[1].iterdir() if _p.is_dir() and not _p.name.startswith(("_", "."))]

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from project import ROOT  # the volume's folder (scripts/common/project.py)
from project import CHAPTERS, CONFIG, IS_PAPER, NAME, PAPER_ID
TOC = CHAPTERS / "_toc.yaml"
FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


@dataclass
class Entry:
    id: str
    number: int | None = None        # chapter number (None for front/back matter)
    part: str | None = None
    kind: str = "chapter"            # front | chapter | back
    seed: dict = field(default_factory=dict)

    @property
    def short_title(self) -> str | None:
        """Simplified label from _toc.yaml (`{id: ..., short-title: "Syriac Tradition"}`), as in the
        proposal's list of contributors; the formal title is the chapter's own `title:`."""
        v = self.seed.get("short-title")
        return str(v) if v else None

    @property
    def path(self) -> Path:
        return CHAPTERS / f"{self.id}.md"


def load(path: Path = TOC) -> tuple[dict, list[Entry]]:
    """-> (volume metadata, entries in book order)."""
    if IS_PAPER and not path.exists():               # a paper has no chapter list: it is its one text
        return {"title": NAME}, [Entry(PAPER_ID, None, None, "front", {})]
    toc = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    toc = toc or {}
    if CONFIG.get("type") == "facing":               # a facing translation: the order is contents.yaml at the top
        return toc.get("volume", {}) or {"title": NAME}, _facing_entries()
    if "chapters" in toc and "contents" not in toc:
        raise SystemExit(f"{path} still has the old `chapters:` list (number/part/title/authors/status per "
                         "chapter) -- migrate it with `python3 scripts/common/migrate_toc.py`")
    volume = toc.get("volume", {})
    entries: list[Entry] = []
    n = 0
    seen_part = False
    for item in toc.get("contents", []):
        if isinstance(item, dict) and "part" in item:
            seen_part = True
            for ch in item.get("chapters", []):
                cid, seed = _id_seed(ch)
                n += 1
                entries.append(Entry(cid, n, str(item["part"]), "chapter", seed))
        else:
            cid, seed = _id_seed(item)
            entries.append(Entry(cid, None, None, "back" if seen_part else "front", seed))
    return volume, entries


def _facing_entries() -> list[Entry]:
    """The one-language chapters of a facing translation, in contents.yaml's order: front matter before the first
    facing part, back matter after it. The facing parts themselves are not chapters (see scripts/facing/)."""
    import facing_model as FM
    out, seen_text = [], False
    for e in FM.read_contents(ROOT):
        if e.kind == "facing":
            seen_text = True
        elif e.kind == "chapter" and (ROOT / e.target).resolve().parent == CHAPTERS.resolve():
            out.append(Entry(e.chapter_id, None, None, "back" if seen_text else "front", {}))
    return out


def _id_seed(item) -> tuple[str, dict]:
    if isinstance(item, dict):
        return str(item["id"]), {k: v for k, v in item.items() if k != "id"}
    return str(item), {}


def frontmatter(path: Path) -> dict:
    """Parsed YAML frontmatter of a chapter file ({} if none / unreadable)."""
    try:
        m = FRONTMATTER_RE.match(path.read_text(encoding="utf-8"))
        return (yaml.safe_load(m.group(1)) or {}) if m else {}
    except (OSError, yaml.YAMLError):
        return {}


def authors(meta: dict) -> list[dict]:
    """Author list as maps {name, affiliation, email, orcid}. `author:` entries may be plain names
    or maps; a chapter-wide `affiliation:` (older files) is the default for those without their own."""
    raw = meta.get("author") or []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    default = meta.get("affiliation")
    out = []
    for a in raw:
        if isinstance(a, dict):
            d = {k: (str(v) if v is not None else None) for k, v in a.items()}
            d.setdefault("affiliation", default)
            if not d.get("affiliation"):
                d["affiliation"] = default
        else:
            d = {"name": str(a), "affiliation": default}
        out.append(d)
    return out
