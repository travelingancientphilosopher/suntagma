"""paths.py --- where a project's chapter files and bibliography are.

A volume keeps its chapters in chapters/ (with _toc.yaml) and its bibliography in bib/volume.bib. A paper is a volume
with one chapter, `paper`, whose file is paper.md at the top of its folder, next to paper-library.bib. project.yaml can
name other places (`chapters:`, `bibliography:`); the engine's scripts read the same settings (scripts/common/project.py).
Standard library only: project.yaml is read as flat `key: value` lines.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

PAPER_ID = "paper"
_CACHE: dict[str, tuple[float, dict]] = {}
_LINE = re.compile(r"""^([A-Za-z][\w-]*):[ \t]*("(?:[^"\\]|\\.)*"|'[^']*'|[^#\n]*?)[ \t]*(?:#.*)?$""", re.M)


def config(root) -> dict:
    p = Path(root) / "project.yaml"
    try:
        mt = p.stat().st_mtime
    except OSError:
        return {}
    hit = _CACHE.get(str(p))
    if hit and hit[0] == mt:
        return hit[1]
    out = {}
    for m in _LINE.finditer(p.read_text(encoding="utf-8")):
        v = m.group(2)
        try:
            v = json.loads(v) if v.startswith('"') else v[1:-1] if v.startswith("'") else v
        except ValueError:
            pass
        out[m.group(1)] = v
    _CACHE[str(p)] = (mt, out)
    return out


def is_paper(root) -> bool:
    return config(root).get("type") == "paper"


def is_facing(root) -> bool:
    """A facing translation: text/<part>.<left>.md + .<right>.md pairs, chapters/ for the rest, contents.yaml for the order."""
    return config(root).get("type") == "facing"


def chapters_dir(root) -> Path:
    c = config(root)
    return Path(root) / (c.get("chapters") or ("." if c.get("type") == "paper" else "chapters"))


def bib_rel(root) -> str:
    c = config(root)
    return c.get("bibliography") or {"paper": "paper-library.bib", "facing": "library.bib"}.get(c.get("type"), "bib/volume.bib")


def bib_file(root) -> Path:
    return Path(root) / bib_rel(root)


def chapter_file(root, cid: str) -> Path:
    return chapters_dir(root) / f"{cid}.md"


def chapter_rel(root, cid: str) -> str:
    """The chapter's path relative to the project, as Git names it (chapters/<id>.md, or paper.md)."""
    d = config(root).get("chapters") or ("." if is_paper(root) else "chapters")
    d = d.strip("/").removeprefix("./")
    return f"{cid}.md" if d in ("", ".") else f"{d}/{cid}.md"


def chapters_rel(root) -> str:
    """The chapter folder relative to the project ('.' for a paper)."""
    d = (config(root).get("chapters") or ("." if is_paper(root) else "chapters")).strip("/").removeprefix("./")
    return d or "."


def chapter_files(root, pattern: str = "*.md") -> list[Path]:
    """The chapter files: chapters/<pattern> in a volume; in a paper only paper.md (and the importer's
    paper_reviewed.md), never README.md or anything else at the top of the folder."""
    if is_paper(root):
        d = chapters_dir(root)
        return sorted(p for p in (d / f"{PAPER_ID}.md", d / f"{PAPER_ID}_reviewed.md") if p.exists())
    return sorted(chapters_dir(root).glob(pattern))


def baselines_dir(root) -> Path:
    return chapters_dir(root) / ".baselines"


def toc_file(root) -> Path:
    return chapters_dir(root) / "_toc.yaml"


def cid_of(root, rel: str) -> str | None:
    """'chapters/04-x.md' -> '04-x' (a paper: 'paper.md' -> 'paper'); None for any other file."""
    rel = rel.strip()
    d = chapters_rel(root)
    if is_paper(root):
        return PAPER_ID if rel == chapter_rel(root, PAPER_ID) else None
    m = re.fullmatch(re.escape(d) + r"/([^/]+)\.md", rel)
    return m.group(1) if m else None


def sync_csl(root) -> list[str]:
    """Make the citation style in the house style's pandoc defaults files (style/defaults/*.yaml) the one project.yaml
    names. Those files are what pandoc reads, and they only followed project.yaml when the style was chosen in the app,
    so a `csl:` edited in project.yaml (or set up by hand) was shown as the project's style but not used. Returns the
    files it changed."""
    import re
    from pathlib import Path
    root = Path(root)
    pj = root / "project.yaml"
    try:
        m = re.search(r"^csl:[ \t]*['\"]?([^'\"\s#]+)", pj.read_text(encoding="utf-8"), re.M)
    except OSError:
        return []
    if not m or not (root / m.group(1)).is_file():
        return []
    want, changed = m.group(1), []
    for f in sorted((root / "style" / "defaults").glob("*.yaml")):
        try:
            s = f.read_text(encoding="utf-8")
        except OSError:
            continue
        n = re.sub(r"(?m)^csl:.*$", "csl: " + want, s)
        if n != s:
            f.write_text(n, encoding="utf-8")
            changed.append(f.name)
    return changed
